from dataclasses import dataclass
from typing import Literal, TypedDict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from selenium.common.exceptions import (
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.wait import WebDriverWait

from upvote.delay import RandomDelay
from upvote.posts import RedditPost
from upvote.reddit import NETWORK_BLOCK_TEXT, REDDIT_HOSTS

COMMENT_LIMIT = 30

_LOAD_MORE_SELECTOR = (
    'faceplate-partial[src*="/more-comments/"]:not(shreddit-comment faceplate-partial)'
)
_READ_PAGE = """
const [postId, loaderSelector, blockedText] = arguments;
const post = document.getElementById(postId);
const tree = document.querySelector(`shreddit-comment-tree[post-id="${postId}"]`);
if (!post || !tree) {
    if (document.body?.innerText.includes(blockedText)) return "blocked";
}

const loader = tree?.querySelector(loaderSelector) ?? null;
const nodes = tree?.querySelectorAll('shreddit-comment') ?? [];
if (!nodes.length && !loader &&
    (tree?.getAttribute('total-comments') ?? post?.getAttribute('comment-count')) !== '0') {
    return null;
}

const comments = Array.from(nodes, node => {
    const depth = node.getAttribute('depth');
    const body = depth === '0' && Array.from(node.querySelectorAll('[slot="comment"]'))
        .find(element => element.closest('shreddit-comment') === node);
    const actionRow = body
        ? Array.from(node.querySelectorAll('shreddit-comment-action-row'))
            .find(element => element.closest('shreddit-comment') === node)
        : undefined;
    const rawScore = node.getAttribute('score');
    // Reddit uses 1 as a placeholder for hidden scores on unloaded action rows.
    const hiddenScore = actionRow ? actionRow.hasAttribute('is-score-hidden') : rawScore === '1';
    return {
        depth,
        post_id: node.getAttribute('postid'),
        reddit_id: node.getAttribute('thingid'),
        author: node.getAttribute('author'),
        body: body ? body.innerText.trim() : '',
        score: hiddenScore ? null : (actionRow?.getAttribute('score') ?? rawScore),
    };
});
const postBody = Array.from(post?.querySelectorAll('[slot="text-body"]') ?? [])
    .find(element => element.closest('shreddit-post') === post);
return {comments, loader, post_body: postBody?.innerText.trim() || null};
"""
_OPEN_NEXT_PAGE = """
const loader = arguments[0];
loader.scrollIntoView({block: 'center'});
if (loader.getAttribute('loading') === 'action') {
    loader.querySelector('button')?.click();
}
"""
_REMOVED_COMMENT_BODIES = {"[deleted]", "[removed]", "[removedbyreddit]"}


@dataclass(frozen=True)
class RedditComment:
    reddit_id: str
    body: str
    author: str | None = None
    translated_body: str | None = None
    score: int | None = None


@dataclass(frozen=True)
class RedditDiscussion:
    comments: list[RedditComment]
    post_body: str | None = None


class CommentLoadError(RuntimeError):
    pass


class _CommentRow(TypedDict):
    depth: str | None
    post_id: str | None
    reddit_id: str | None
    author: str | None
    body: str
    score: str | None


class _CommentPage(TypedDict):
    comments: list[_CommentRow]
    loader: WebElement | None
    post_body: str | None


def _root_comments(page: _CommentPage, post_id: str) -> dict[str, _CommentRow]:
    roots: dict[str, _CommentRow] = {}
    for row in page["comments"]:
        reddit_id = row["reddit_id"]
        if row["depth"] == "0" and row["post_id"] == post_id and reddit_id:
            roots.setdefault(reddit_id, row)
    return roots


class RedditCommentParser:
    def __init__(
        self, driver: WebDriver, delay: RandomDelay, *, timeout: float = 10
    ) -> None:
        self.driver = driver
        self.delay = delay
        self.timeout = timeout

    def parse(self, post: RedditPost) -> RedditDiscussion:
        try:
            return self._parse(post)
        except TimeoutException:
            raise CommentLoadError("Reddit не загрузил обсуждение вовремя.") from None
        except ValueError, WebDriverException:
            raise CommentLoadError("Не удалось открыть обсуждение Reddit.") from None

    def _parse(self, post: RedditPost) -> RedditDiscussion:
        url = urlsplit(post.url)
        if url.scheme != "https" or url.hostname not in REDDIT_HOSTS:
            raise ValueError("Некорректная ссылка на пост Reddit.")
        post_id = f"t3_{post.reddit_id}"
        query = [
            (key, value)
            for key, value in parse_qsl(url.query, keep_blank_values=True)
            if key != "sort"
        ]
        query.append(("sort", "top"))
        self.driver.set_page_load_timeout(self.timeout)
        self.driver.get(urlunsplit(url._replace(query=urlencode(query), fragment="")))
        self.delay.wait()

        collected: dict[str, RedditComment] = {}
        seen_ids: set[str] = set()
        wait = WebDriverWait(self.driver, self.timeout)
        page = wait.until(lambda _: self._read_page(post_id))
        post_body = page.get("post_body")
        while True:
            roots = _root_comments(page, post_id)
            seen_ids.update(roots)
            for reddit_id, row in roots.items():
                body = row["body"].strip()
                if not body or "".join(body.lower().split()) in _REMOVED_COMMENT_BODIES:
                    continue
                raw_score = row["score"]
                try:
                    score = int(raw_score) if raw_score is not None else None
                except ValueError:
                    score = None
                collected.setdefault(
                    reddit_id,
                    RedditComment(reddit_id, body, row["author"], score=score),
                )
                if len(collected) == COMMENT_LIMIT:
                    return RedditDiscussion(list(collected.values()), post_body)

            if page["loader"] is None:
                return RedditDiscussion(list(collected.values()), post_body)
            try:
                self.driver.execute_script(_OPEN_NEXT_PAGE, page["loader"])
            except StaleElementReferenceException:
                # The lazy loader can disappear as its results arrive.
                pass
            self.delay.wait()
            try:
                page = wait.until(lambda _: self._next_page(post_id, seen_ids))
            except TimeoutException:
                if collected:
                    return RedditDiscussion(list(collected.values()), post_body)
                raise

    def _read_page(self, post_id: str) -> _CommentPage | Literal[False]:
        page: _CommentPage | Literal["blocked"] | None = self.driver.execute_script(
            _READ_PAGE, post_id, _LOAD_MORE_SELECTOR, NETWORK_BLOCK_TEXT
        )
        if page == "blocked":
            raise CommentLoadError("Reddit заблокировал доступ к обсуждению.")
        return page if page is not None else False

    def _next_page(
        self, post_id: str, seen_ids: set[str]
    ) -> _CommentPage | Literal[False]:
        page = self._read_page(post_id)
        if page is not False and (
            page["loader"] is None or _root_comments(page, post_id).keys() - seen_ids
        ):
            return page
        return False
