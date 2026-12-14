from asyncio import Task, TimeoutError, create_task, gather, sleep, to_thread
from collections.abc import Callable, Coroutine
from functools import wraps
from pathlib import Path
from typing import Any, ParamSpec, TypeVar

import aiofiles
import yt_dlp
from aiohttp import ClientError, ClientSession, ClientTimeout
from msgspec import Struct, convert
from tqdm.asyncio import tqdm

from astrbot.api import logger

from .config import PluginConfig
from .constants import COMMON_HEADER
from .exception import (
    DownloadException,
    DurationLimitException,
    ParseException,
    SizeLimitException,
    ZeroSizeException,
)
from .utils import LimitedSizeDict, generate_file_name, merge_av, safe_unlink

P = ParamSpec("P")
T = TypeVar("T")


def auto_task(func: Callable[P, Coroutine[Any, Any, T]]) -> Callable[P, Task[T]]:
    """装饰器：自动将异步函数调用转换为 Task, 完整保留类型提示"""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> Task[T]:
        coro = func(*args, **kwargs)
        name = " | ".join(str(arg) for arg in args if isinstance(arg, str))
        return create_task(coro, name=func.__name__ + " | " + name)

    return wrapper


class VideoInfo(Struct):
    title: str
    """标题"""
    channel: str
    """频道名称"""
    uploader: str
    """上传者 id"""
    duration: int
    """时长"""
    timestamp: int
    """发布时间戳"""
    thumbnail: str
    """封面图片"""
    description: str
    """简介"""
    channel_id: str
    """频道 id"""

    @property
    def author_name(self) -> str:
        return f"{self.channel}@{self.uploader}"


class Downloader:
    """下载器，支持youtube-dlp 和 流式下载"""

    def __init__(self, config: PluginConfig):
        self.cfg = config
        self.max_size = self.cfg.source_max_size
        self.default_headers: dict[str, str] = COMMON_HEADER.copy()
        # 视频信息缓存
        self.info_cache: LimitedSizeDict[str, VideoInfo] = LimitedSizeDict()
        # 用于流式下载的客户端
        self.client = ClientSession(
            timeout=ClientTimeout(total=self.cfg.download_timeout)
        )

    async def close(self):
        """关闭网络客户端"""
        await self.client.close()

    @auto_task
    async def streamd(
        self,
        url: str,
        *,
        file_name: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None | object = ...,
        fallback_urls: list[str] | None = None,
        ranged: bool = False,
    ) -> Path:
        """流式下载（主地址失败时依次尝试备用 CDN 地址）"""
        if not file_name:
            file_name = generate_file_name(url)
        file_path = self.cfg.cache_dir / file_name
        # 如果文件存在，则直接返回
        if file_path.exists():
            return file_path
        headers = headers or self.default_headers
        retries = self.cfg.download_retry_times
        # 主地址 + 备用地址依次尝试；备用是同一流在另一 CDN 节点上的地址
        urls = [url] + [u for u in (fallback_urls or []) if u and u != url]
        last_exc: Exception | None = None
        for cur_url in urls:
            range_tried = False
            for attempt in range(retries + 1):
                try:
                    async with self.client.get(
                        cur_url, headers=headers, allow_redirects=True, proxy=proxy
                    ) as response:
                        if response.status >= 400:
                            raise ClientError(f"HTTP {response.status} {response.reason}")
                        content_length = response.content_length
                        max_bytes = self.max_size * 1024 * 1024

                        if content_length == 0:
                            logger.warning(f"媒体 url: {cur_url}, 大小为 0, 取消下载")
                            raise ZeroSizeException
                        if content_length and content_length > max_bytes:
                            logger.warning(
                                f"媒体 url: {cur_url} 大小 {content_length / 1024 / 1024:.2f} MB 超过 {self.max_size} MB, 取消下载"
                            )
                            raise SizeLimitException

                        downloaded = 0
                        with self.get_progress_bar(file_name, content_length) as bar:
                            async with aiofiles.open(file_path, "wb") as file:
                                async for chunk in response.content.iter_chunked(
                                    1024 * 1024
                                ):
                                    downloaded += len(chunk)
                                    if downloaded > max_bytes:
                                        raise SizeLimitException
                                    await file.write(chunk)
                                    bar.update(len(chunk))

                        if downloaded == 0:
                            logger.warning(f"媒体 url: {cur_url}, 实际大小为 0, 取消下载")
                            raise ZeroSizeException
                        if content_length and downloaded < content_length:
                            raise ClientError(
                                f"HTTP payload incomplete {downloaded}/{content_length}"
                            )

                    return file_path
                except (ZeroSizeException, SizeLimitException):
                    await safe_unlink(file_path)
                    raise
                except (ClientError, TimeoutError) as exc:
                    await safe_unlink(file_path)
                    last_exc = exc
                    if ranged and not range_tried:
                        # 整段 GET 被 CDN 拦时，改分块 Range 下同一地址
                        range_tried = True
                        try:
                            return await self._streamd_ranged(
                                cur_url,
                                headers=headers,
                                proxy=proxy,
                                file_path=file_path,
                            )
                        except (
                            ClientError,
                            TimeoutError,
                            ZeroSizeException,
                            SizeLimitException,
                        ) as rex:
                            await safe_unlink(file_path)
                            last_exc = rex
                            logger.warning(
                                f"分块 Range 下载失败，尝试备用地址 | url: {cur_url}"
                            )
                            break
                    if attempt < retries:
                        await sleep(1 + attempt)
                        continue
                    logger.warning(f"下载失败，尝试备用地址 | url: {cur_url}, file_path: {file_path}")
                    break
        logger.exception(f"下载失败（全部地址均失败） | url: {url}, file_path: {file_path}")
        raise DownloadException("媒体下载失败") from last_exc

    async def _streamd_ranged(
        self,
        url: str,
        *,
        headers: dict[str, str] | None,
        proxy: str | None | object,
        file_path: Path,
    ) -> Path:
        """分块 Range 下载（绕过只拦整段 GET 的 CDN）。

        B 站 CDN 自 2026-12-02 起对整段 GET 回 403，但有明确结尾的分块
        Range 请求回 206。先拿 bytes=0-<chunk-1> 读出总大小，再逐块取完。
        若服务端不支持 Range（回 200），则按整段流式下完。
        """
        chunk_size = 1024 * 1024  # 1MB 一块
        max_bytes = self.max_size * 1024 * 1024
        headers = dict(headers or self.default_headers)

        range_headers = {**headers, "Range": f"bytes=0-{chunk_size - 1}"}
        async with self.client.get(
            url, headers=range_headers, allow_redirects=True, proxy=proxy
        ) as response:
            if response.status >= 400:
                raise ClientError(f"HTTP {response.status} {response.reason}")
            if response.status == 200:
                # 服务端忽略 Range：按整段流式下完
                content_length = response.content_length
                if content_length == 0:
                    raise ZeroSizeException
                if content_length and content_length > max_bytes:
                    raise SizeLimitException
                downloaded = 0
                with self.get_progress_bar(file_path.name, content_length) as bar:
                    async with aiofiles.open(file_path, "wb") as file:
                        async for chunk in response.content.iter_chunked(chunk_size):
                            downloaded += len(chunk)
                            if downloaded > max_bytes:
                                raise SizeLimitException
                            await file.write(chunk)
                            bar.update(len(chunk))
                if downloaded == 0:
                    raise ZeroSizeException
                return file_path
            # 206：解析总大小，并把第一块读进内存
            content_range = response.headers.get("Content-Range", "")
            total = None
            if "/" in content_range:
                try:
                    total = int(content_range.rsplit("/", 1)[1])
                except ValueError:
                    total = None
            if total is None:
                raise ClientError("Range 下载：无 Content-Range 总大小")
            first_chunk = b""
            async for chunk in response.content.iter_chunked(chunk_size):
                first_chunk += chunk

        if total == 0:
            raise ZeroSizeException
        if total > max_bytes:
            raise SizeLimitException
        downloaded = len(first_chunk)
        with self.get_progress_bar(file_path.name, total) as bar:
            async with aiofiles.open(file_path, "wb") as file:
                await file.write(first_chunk)
                bar.update(len(first_chunk))
                while downloaded < total:
                    start = downloaded
                    end = min(start + chunk_size - 1, total - 1)
                    rh = {**headers, "Range": f"bytes={start}-{end}"}
                    async with self.client.get(
                        url, headers=rh, allow_redirects=True, proxy=proxy
                    ) as resp:
                        if resp.status != 206:
                            raise ClientError(f"HTTP {resp.status} {resp.reason}")
                        before = downloaded
                        async for chunk in resp.content.iter_chunked(chunk_size):
                            downloaded += len(chunk)
                            if downloaded > max_bytes:
                                raise SizeLimitException
                            await file.write(chunk)
                            bar.update(len(chunk))
                        if downloaded == before:
                            raise ClientError("Range 下载：某块返回 0 字节")
        if downloaded != total:
            raise ClientError(f"HTTP payload incomplete {downloaded}/{total}")
        return file_path

    @staticmethod
    def get_progress_bar(desc: str, total: int | None = None) -> tqdm:
        """获取进度条 bar

        Args:
            desc (str): 描述
            total (int | None): 总大小. Defaults to None.

        Returns:
            tqdm: 进度条
        """
        return tqdm(
            total=total,
            unit="B",
            unit_scale=True,
            unit_divisor=1024,
            dynamic_ncols=True,
            colour="green",
            desc=desc,
        )

    @auto_task
    async def download_video(
        self,
        url: str,
        *,
        video_name: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        fallback_urls: list[str] | None = None,
        ranged: bool = False,
    ) -> Path:
        if video_name is None:
            video_name = generate_file_name(url, ".mp4")
        return await self.streamd(
            url,
            file_name=video_name,
            headers=headers,
            proxy=proxy,
            fallback_urls=fallback_urls,
            ranged=ranged,
        )

    @auto_task
    async def download_audio(
        self,
        url: str,
        *,
        audio_name: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        fallback_urls: list[str] | None = None,
        ranged: bool = False,
    ) -> Path:
        if audio_name is None:
            audio_name = generate_file_name(url, ".mp3")
        return await self.streamd(
            url,
            file_name=audio_name,
            headers=headers,
            proxy=proxy,
            fallback_urls=fallback_urls,
            ranged=ranged,
        )

    @auto_task
    async def download_file(
        self,
        url: str,
        *,
        file_name: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None | object = ...,
    ) -> Path:
        if file_name is None:
            file_name = generate_file_name(url, ".zip")
        return await self.streamd(
            url, file_name=file_name, headers=headers, proxy=proxy
        )

    @auto_task
    async def download_img(
        self,
        url: str,
        *,
        img_name: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None | object = ...,
    ) -> Path:
        if img_name is None:
            img_name = generate_file_name(url, ".jpg")
        return await self.streamd(url, file_name=img_name, headers=headers, proxy=proxy)

    async def download_imgs_without_raise(
        self,
        urls: list[str],
        *,
        headers: dict[str, str] | None = None,
        proxy: str | None | object = ...,
    ) -> list[Path]:
        paths_or_errs = await gather(
            *[self.download_img(url, headers=headers, proxy=proxy) for url in urls],
            return_exceptions=True,
        )
        return [p for p in paths_or_errs if isinstance(p, Path)]

    @auto_task
    async def download_av_and_merge(
        self,
        v_url: str,
        a_url: str,
        *,
        output_path: Path,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        video_fallback_urls: list[str] | None = None,
        audio_fallback_urls: list[str] | None = None,
        ranged: bool = False,
    ) -> Path:
        """
        download video and audio file by url with stream and merge
        """
        v_path, a_path = await gather(
            self.download_video(
                v_url, headers=headers, proxy=proxy, fallback_urls=video_fallback_urls, ranged=ranged
            ),
            self.download_audio(
                a_url, headers=headers, proxy=proxy, fallback_urls=audio_fallback_urls, ranged=ranged
            ),
        )
        await merge_av(v_path=v_path, a_path=a_path, output_path=output_path)
        return output_path

    async def ytdlp_extract_info(
        self,
        url: str,
        *,
        cookiefile: Path | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        format: str | None = None,
    ) -> VideoInfo:
        if (info := self.info_cache.get(url)) is not None:
            return info
        opts = {
            "quiet": True,
            "skip_download": True,
            "http_headers": headers or self.default_headers,
        }
        if proxy:
            opts["proxy"] = proxy
        if cookiefile and cookiefile.is_file():
            opts["cookiefile"] = str(cookiefile)
        if format:
            opts["format"] = format
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore
            raw = await to_thread(ydl.extract_info, url, download=False)
            if not raw:
                raise ParseException("获取视频信息失败")
        info = convert(raw, VideoInfo)
        self.info_cache[url] = info
        return info

    async def ytdlp_extract_raw(
        self,
        url: str,
        *,
        cookiefile: Path | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        format: str | None = None,
    ) -> dict[str, Any]:
        opts = {
            "quiet": True,
            "skip_download": True,
            "http_headers": headers or self.default_headers,
        }
        if proxy:
            opts["proxy"] = proxy
        if cookiefile and cookiefile.is_file():
            opts["cookiefile"] = str(cookiefile)
        if format:
            opts["format"] = format

        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore
            raw = await to_thread(ydl.extract_info, url, download=False)
            if not isinstance(raw, dict):
                raise ParseException("yt-dlp 返回数据异常")
            return raw  # type: ignore

    @auto_task
    async def ytdlp_download_video(
        self,
        url: str,
        *,
        cookiefile: Path | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        format: str | None = None,
        node: bool = False,
    ) -> Path:
        info = await self.ytdlp_extract_info(
            url, cookiefile=cookiefile, headers=headers, proxy=proxy
        )
        if info.duration > self.cfg.max_duration:
            raise DurationLimitException

        video_path = self.cfg.cache_dir / generate_file_name(url, ".mp4")
        if video_path.exists():
            return video_path

        opts = {
            "outtmpl": str(video_path),
            "merge_output_format": "mp4",
            # "format": f"bv[filesize<={info.duration // 10 + 10}M]+ba/b[filesize<={info.duration // 8 + 10}M]",
            # "format": "bv*[height<=720]+ba/b[height<=720]",
            "format": format or "best",
            "postprocessors": [
                {"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}
            ],
            "http_headers": headers or self.default_headers,
        }
        if proxy:
            opts["proxy"] = proxy
        if cookiefile and cookiefile.is_file():
            opts["cookiefile"] = str(cookiefile)
        if node:
            opts["js_runtimes"] = {"node": {}}

        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore
            await to_thread(ydl.download, [url])
        return video_path

    @auto_task
    async def ytdlp_download_video_relaxed(
        self,
        url: str,
        *,
        cookiefile: Path | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        format: str | None = None,
        node: bool = False,
    ) -> Path:
        file_stem = generate_file_name(url)
        video_path = self.cfg.cache_dir / f"{file_stem}.mp4"
        if video_path.exists():
            return video_path

        opts = {
            "outtmpl": str(self.cfg.cache_dir / file_stem) + ".%(ext)s",
            "merge_output_format": "mp4",
            "format": format or None,
            "postprocessors": [
                {"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}
            ],
            "http_headers": headers or self.default_headers,
            "quiet": True,
            "no_warnings": True,
        }
        if not opts["format"]:
            opts.pop("format")
        if proxy:
            opts["proxy"] = proxy
        if cookiefile and cookiefile.is_file():
            opts["cookiefile"] = str(cookiefile)
        if node:
            opts["js_runtimes"] = {"node": {}}

        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore
            await to_thread(ydl.download, [url])
        if video_path.exists():
            return video_path

        candidates = sorted(self.cfg.cache_dir.glob(f"{file_stem}*.mp4"))
        if candidates:
            return candidates[0]
        raise DownloadException("yt-dlp 视频下载失败")

    @auto_task
    async def ytdlp_download_audio(
        self,
        url: str,
        *,
        cookiefile: Path | None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        format: str | None = None,
    ) -> Path:
        file_name = generate_file_name(url)
        audio_path = self.cfg.cache_dir / f"{file_name}.flac"
        if audio_path.exists():
            return audio_path

        opts = {
            "outtmpl": str(self.cfg.cache_dir / file_name) + ".%(ext)s",
            "format": format or "bestaudio/best",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "flac",
                    "preferredquality": "0",
                }
            ],
            "cookiefile": None,
            "http_headers": headers or self.default_headers,
        }
        if proxy:
            opts["proxy"] = proxy
        if cookiefile and cookiefile.is_file():
            opts["cookiefile"] = str(cookiefile)

        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore
            await to_thread(ydl.download, [url])
        return audio_path
