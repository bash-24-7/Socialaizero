"""Fail-closed, unattended rendering of one validated candidate video."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import secrets_loader
from publishing import records_store
from video.content_adapter import (
    VideoPackageError,
    build_video_package,
    candidate_to_raw_tweet,
)

BASE_DIR = Path.home() / "SocialAI-Zero"
DEFAULT_STUDIO_SOURCE = BASE_DIR / "video_studio"
DEFAULT_HEARTBEAT = BASE_DIR / "output" / "analysis" / "supervisor_heartbeat.json"
ALLOWED_FPS = {24.0, 30.0, 60.0}
CHILD_ENV_KEYS = (
    "CHANNEL_HANDLE", "PEXELS_API_KEY", "TTS_ENGINE", "VOICE_SAMPLE",
    "TTS_SPEED", "TTS_FALLBACK_EDGE", "WHISPER_MODEL", "TTS_WHISPER",
    "TTS_VOICE", "TTS_RATE", "PIPER_MODEL", "PUPPETEER_EXECUTABLE_PATH",
)


def _integer(env, name, default):
    try:
        return int(env.get(name, default))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer") from error


@dataclass(frozen=True)
class RenderConfig:
    jobs_root: Path
    studio_source: Path
    studio_home: str
    lock_path: Path | None = None
    studio_mode: str = "auto"
    heartbeat_path: Path = DEFAULT_HEARTBEAT
    min_battery_percent: int = 30
    max_battery_temp_c: float = 42.0
    min_free_bytes: int = 3 * 1024 ** 3
    min_mem_available_bytes: int = 1536 * 1024 ** 2
    max_file_bytes: int = 100 * 1024 ** 2
    timeout_seconds: int = 5400
    tts_retry_backoff_seconds: int = 30
    width: int = 1080
    height: int = 1920
    fps: int = 30
    visual_qa: bool = True
    lofi_dir: Path = BASE_DIR / "tools" / "open-lofi"

    @classmethod
    def from_environ(cls, env):
        return cls(
            jobs_root=Path(env.get("VIDEO_JOBS_ROOT", BASE_DIR / "output" / "video_jobs")),
            lock_path=Path(env["VIDEO_RENDER_LOCK_PATH"]) if env.get("VIDEO_RENDER_LOCK_PATH") else None,
            studio_source=Path(env.get("VIDEO_STUDIO_SOURCE", DEFAULT_STUDIO_SOURCE)),
            studio_home=env.get("VIDEO_STUDIO_HOME") or "/root/video_studio",
            studio_mode=env.get("VIDEO_STUDIO_MODE", "auto"),
            heartbeat_path=Path(env.get("SUPERVISOR_HEARTBEAT_PATH", DEFAULT_HEARTBEAT)),
            min_battery_percent=_integer(env, "VIDEO_MIN_BATTERY_PERCENT", 30),
            max_battery_temp_c=float(env.get("VIDEO_MAX_BATTERY_TEMP_C", 42)),
            min_free_bytes=_integer(env, "VIDEO_MIN_FREE_BYTES", 3 * 1024 ** 3),
            min_mem_available_bytes=_integer(env, "VIDEO_MIN_MEM_AVAILABLE_BYTES", 1536 * 1024 ** 2),
            max_file_bytes=_integer(env, "VIDEO_MAX_FILE_BYTES", 100 * 1024 ** 2),
            timeout_seconds=_integer(env, "RENDER_TIMEOUT", 5400),
            tts_retry_backoff_seconds=_integer(env, "VIDEO_TTS_RETRY_BACKOFF_SECONDS", 30),
            width=_integer(env, "VIDEO_RENDER_WIDTH", 1080),
            height=_integer(env, "VIDEO_RENDER_HEIGHT", 1920),
            fps=_integer(env, "VIDEO_RENDER_FPS", 30),
            visual_qa=str(env.get("VIDEO_VISUAL_QA", "1")).lower() not in {"0", "false", "no"},
            lofi_dir=Path(env.get("VIDEO_LOFI_DIR", BASE_DIR / "tools" / "open-lofi")),
        )


@dataclass
class RenderResult:
    candidate_id: str
    status: str
    job_dir: str
    video_path: str | None = None
    sha256: str | None = None
    duration: float | None = None
    fps: float | None = None
    size: int | None = None
    render_seconds: float | None = None
    tts_engine: str | None = None
    fallbacks_used: list[str] = field(default_factory=list)
    input_hash: str | None = None
    error_code: str | None = None
    retryable: bool = False

    @property
    def ok(self):
        return self.status in {"OK", "REUSED"}

    def to_dict(self):
        result = asdict(self)
        result["ok"] = self.ok
        return result


class VideoRenderError(RuntimeError):
    def __init__(self, code, *, retryable=False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def _candidate_id(candidate):
    value = candidate.get("candidate_id") if isinstance(candidate, dict) else None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise VideoRenderError("VIDEO_CANDIDATE_INVALID")
    return value


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path, data):
    path = Path(path)
    # Shared Android/FUSE storage cannot flock. Lock the exact target hash on
    # private storage while retaining records_store's atomic durable write.
    lock_name = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()
    lock_path = Path.home() / ".socialai-zero" / "json-locks" / f"{lock_name}.lock"
    records_store.ensure_private_directory(lock_path.parent)
    handle = records_store.open_private_lock_file(lock_path)
    deadline = time.monotonic() + 10
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    raise VideoRenderError("VIDEO_STATE_LOCK_UNAVAILABLE") from error
                time.sleep(0.05)
        records_store.atomic_durable_write_json(path, data)
    finally:
        handle.close()


def _load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _frame_rate(value):
    try:
        numerator, denominator = str(value).split("/", 1)
        result = float(numerator) / float(denominator)
        return result if result > 0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _has_faststart(path):
    """Return true only when a top-level moov box precedes mdat."""
    try:
        with Path(path).open("rb") as stream:
            offset = 0
            while True:
                header = stream.read(8)
                if len(header) < 8:
                    return False
                size = int.from_bytes(header[:4], "big")
                kind = header[4:8]
                header_size = 8
                if size == 1:
                    extended = stream.read(8)
                    if len(extended) < 8:
                        return False
                    size = int.from_bytes(extended, "big")
                    header_size = 16
                elif size == 0:
                    size = Path(path).stat().st_size - offset
                if size < header_size:
                    return False
                if kind == b"moov":
                    return True
                if kind == b"mdat":
                    return False
                stream.seek(size - header_size, 1)
                offset += size
    except OSError:
        return False


class RenderService:
    def __init__(
        self, config, *, runner=None, package_builder=None, raw_tweet_mapper=None,
        battery_reader=None, mem_reader=None, disk_usage_fn=None, sleep_fn=None,
        cleanup_fn=None, secret_fn=None, environ=None,
    ):
        self.config = config
        self.environ = dict(os.environ if environ is None else environ)
        self.runner = runner or subprocess
        self.package_builder = package_builder or build_video_package
        self.raw_tweet_mapper = raw_tweet_mapper or candidate_to_raw_tweet
        self.battery_reader = battery_reader
        self.mem_reader = mem_reader
        self.disk_usage_fn = disk_usage_fn or shutil.disk_usage
        self.sleep_fn = sleep_fn or time.sleep
        self.cleanup_fn = cleanup_fn or self._cleanup_process_group
        self.secret_fn = secret_fn or secrets_loader.get_secret

    @contextlib.contextmanager
    def _render_lock(self):
        path = self.config.lock_path or (Path.home() / ".socialai-zero" / "video-render.lock")
        records_store.ensure_private_directory(path.parent)
        handle = records_store.open_private_lock_file(path)
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise VideoRenderError("VIDEO_RENDER_ACTIVE") from error
            except OSError as error:
                raise VideoRenderError("VIDEO_RENDER_LOCK_UNAVAILABLE") from error
            yield
        finally:
            handle.close()

    def _read_battery(self):
        try:
            completed = self.runner.run(
                ["termux-battery-status"], capture_output=True, text=True,
                timeout=10, check=False,
            )
            data = json.loads(completed.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise VideoRenderError("VIDEO_BATTERY_UNKNOWN") from error
        if completed.returncode != 0 or not isinstance(data, dict):
            raise VideoRenderError("VIDEO_BATTERY_UNKNOWN")
        return data

    def _read_mem_available(self):
        try:
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError) as error:
            raise VideoRenderError("VIDEO_MEMORY_UNKNOWN") from error
        raise VideoRenderError("VIDEO_MEMORY_UNKNOWN")

    def _studio_mode(self):
        configured = self.config.studio_mode
        if configured not in {"auto", "bind-mount", "debian-copy"}:
            raise VideoRenderError("VIDEO_STUDIO_MODE_INVALID")
        if configured != "auto":
            return configured
        resolved = str(self.config.studio_source.resolve())
        if resolved.startswith(("/sdcard/", "/storage/emulated/0/")):
            return "debian-copy"
        return "bind-mount"

    def _prepare_inputs(self, candidate, hero_path):
        candidate_id = _candidate_id(candidate)
        job_dir = self.config.jobs_root / candidate_id
        job_dir.mkdir(parents=True, exist_ok=True)
        script = self.package_builder(candidate)
        raw_tweet = self.raw_tweet_mapper(candidate)
        _atomic_json(job_dir / "script.json", script)
        _atomic_json(job_dir / "raw_tweet.json", raw_tweet)

        hero = Path(hero_path).expanduser()
        if not hero.is_file():
            raise VideoRenderError("VIDEO_HERO_INVALID")
        suffix = hero.suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg"}:
            raise VideoRenderError("VIDEO_HERO_INVALID")
        with hero.open("rb") as stream:
            magic = stream.read(8)
        valid_magic = magic.startswith(b"\x89PNG") if suffix == ".png" else magic.startswith(b"\xff\xd8\xff")
        if not valid_magic:
            raise VideoRenderError("VIDEO_HERO_INVALID")
        destination = job_dir / ("hero.png" if suffix == ".png" else "hero.jpg")
        temporary = destination.with_name(destination.name + ".part")
        shutil.copyfile(hero, temporary)
        os.replace(temporary, destination)
        self._seed_lofi_music(candidate_id)
        return job_dir

    def _seed_lofi_music(self, candidate_id):
        """Seed studio public/bg_music.mp3 from the local OpenLo-Fi clone.

        Deterministic per candidate (sha256 of candidate_id modulo the
        catalog). Fail-soft: any catalog/track problem leaves the
        prepare step's synthesised placeholder fallback untouched.
        """
        try:
            catalog = json.loads(
                (self.config.lofi_dir / "catalog.json").read_text(encoding="utf-8")
            )
            tracks = [
                t for t in (catalog.get("tracks") or [])
                if isinstance(t, dict) and t.get("filename")
            ]
            if not tracks:
                return
            index = int(
                hashlib.sha256(str(candidate_id).encode("utf-8")).hexdigest()[:8], 16
            ) % len(tracks)
            filename = Path(str(tracks[index]["filename"])).name
            source = self.config.lofi_dir / "selected" / filename
            if not source.is_file():
                source = self.config.lofi_dir / filename
            if not source.is_file():
                return
            public = self.config.studio_source / "public"
            public.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, public / "bg_music.mp3")
        except Exception:
            return

    def _input_hash(self, job_dir):
        hero = job_dir / "hero.png"
        if not hero.is_file():
            hero = job_dir / "hero.jpg"
        try:
            payload = {
                "script": _sha256_file(job_dir / "script.json"),
                "raw_tweet": _sha256_file(job_dir / "raw_tweet.json"),
                "hero": _sha256_file(hero),
                "build_script": _sha256_file(self.config.studio_source / "scripts" / "build.sh"),
                "prepare_script": _sha256_file(self.config.studio_source / "scripts" / "prepare_assets.py"),
                "width": self.config.width,
                "height": self.config.height,
                "fps": self.config.fps,
            }
        except OSError as error:
            raise VideoRenderError("VIDEO_TOOLCHAIN_UNAVAILABLE") from error
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _reuse(self, candidate_id, job_dir, input_hash):
        report = _load_json(job_dir / "render_report.json")
        if not isinstance(report, dict) or report.get("status") != "OK":
            return None
        if report.get("input_hash") != input_hash:
            return None
        video = job_dir / "viral_short.mp4"
        if not video.is_file() or not report.get("sha256"):
            return None
        if _sha256_file(video) != report["sha256"]:
            return None
        return RenderResult(
            candidate_id=candidate_id, status="REUSED", job_dir=str(job_dir),
            video_path=str(video), sha256=report["sha256"],
            duration=report.get("duration"), fps=report.get("fps"),
            size=report.get("size"), render_seconds=report.get("render_seconds"),
            tts_engine=report.get("tts_engine"),
            fallbacks_used=list(report.get("fallbacks_used") or []),
            input_hash=input_hash,
        )

    def _preflight(self, job_dir):
        battery = self.battery_reader() if self.battery_reader else self._read_battery()
        try:
            level = float(battery.get("percentage"))
            temperature = float(battery.get("temperature"))
        except (TypeError, ValueError, AttributeError) as error:
            raise VideoRenderError("VIDEO_BATTERY_UNKNOWN") from error
        plugged = str(battery.get("plugged", "")).upper()
        status = str(battery.get("status", "")).upper()
        charging = plugged not in {"", "UNPLUGGED", "NONE"} or status in {"CHARGING", "FULL"}
        if level < self.config.min_battery_percent and not charging:
            raise VideoRenderError("VIDEO_BATTERY_LOW")
        if temperature >= self.config.max_battery_temp_c:
            raise VideoRenderError("VIDEO_BATTERY_HOT")
        if self.disk_usage_fn(job_dir).free < self.config.min_free_bytes:
            raise VideoRenderError("VIDEO_STORAGE_LOW")
        available = self.mem_reader() if self.mem_reader else self._read_mem_available()
        if available < self.config.min_mem_available_bytes:
            raise VideoRenderError("VIDEO_MEMORY_LOW")
        heartbeat = _load_json(self.config.heartbeat_path)
        if isinstance(heartbeat, dict) and heartbeat.get("workflow_active") is True:
            raise VideoRenderError("VIDEO_AUTOX_ACTIVE")
        if self.config.heartbeat_path.exists() and heartbeat is None:
            raise VideoRenderError("VIDEO_AUTOX_STATE_UNKNOWN")

    def _event(self, job_dir, candidate_id, step, started, **details):
        record = {
            "timestamp": time.time(),
            "candidate_id": candidate_id,
            "step": step,
            "elapsed_ms": max(0, round((time.monotonic() - started) * 1000)),
            **details,
        }
        with (job_dir / "render_events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, sort_keys=True) + "\n")

    def _wake_lock(self):
        completed = self.runner.run(["termux-wake-lock"], capture_output=True, timeout=10, check=False)
        if completed.returncode != 0:
            raise VideoRenderError("VIDEO_WAKE_LOCK_FAILED")

    def _wake_unlock(self):
        self.runner.run(["termux-wake-unlock"], capture_output=True, timeout=10, check=False)

    def _child_environment(self, job_dir):
        env = {
            "PATH": self.environ.get("PATH", os.defpath),
            "HOME": self.environ.get("HOME", str(Path.home())),
            "JOB_DIR": str(job_dir),
            "VIDEO_STUDIO_HOME": self.config.studio_home,
            "REMOTION_FPS": str(self.config.fps),
            "REMOTION_CONCURRENCY": "1",
            "VTS_FPS_OVERRIDE": str(self.config.fps),
            "VTS_CONCURRENCY_OVERRIDE": "1",
            "RENDER_TIMEOUT": str(self.config.timeout_seconds),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for key in CHILD_ENV_KEYS:
            value = self.environ.get(key)
            if not value and key in {"CHANNEL_HANDLE", "PEXELS_API_KEY"}:
                value = self.secret_fn(key)
            if value:
                env[key] = str(value)
        return env

    def _proot_argv(self, job_dir, env):
        args = [
            "proot-distro", "login", "debian", "--shared-tmp",
            "--bind", f"{job_dir}:{job_dir}",
        ]
        if self._studio_mode() == "bind-mount":
            source = str(self.config.studio_source.resolve())
            args.extend(["--bind", f"{source}:{self.config.studio_home}"])
        voice_sample = env.get("VOICE_SAMPLE")
        if voice_sample:
            sample = Path(voice_sample)
            if not sample.is_absolute():
                sample = self.config.studio_source / sample
            if sample.is_file():
                resolved = str(sample.resolve())
                env["VOICE_SAMPLE"] = resolved
                args.extend(["--bind", f"{resolved}:{resolved}"])
        # proot-distro login does not preserve arbitrary environment
        # variables, so pass the full child environment explicitly:
        # JOB_DIR/props paths/etc. must reach build.sh/prepare_assets,
        # otherwise prepare falls back to standalone studio paths and
        # dies with "build/script.json not found" (live-verified).
        env_assignments = [
            f"{key}={value}"
            for key, value in env.items()
            # PATH/HOME are set explicitly above (proot Debian values);
            # the Termux HOME would break venv discovery in build.sh.
            if key not in ("PATH", "HOME")
        ]
        args.extend([
            "--", "env",
            f"HOME={self.environ.get('VIDEO_DEBIAN_HOME', '/root')}",
            "PATH=" + self.environ.get(
                "VIDEO_DEBIAN_PATH",
                "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ),
            *env_assignments,
            "bash", f"{self.config.studio_home}/scripts/build.sh",
        ])
        return args

    def _cleanup_process_group(self, process):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def _run_attempt(self, job_dir):
        env = self._child_environment(job_dir)
        args = self._proot_argv(job_dir, env)
        try:
            with (job_dir / "render.log").open("ab") as log:
                process = self.runner.Popen(
                    args, stdout=log, stderr=subprocess.STDOUT, env=env,
                    start_new_session=True,
                )
        except OSError as error:
            raise VideoRenderError("VIDEO_TOOLCHAIN_UNAVAILABLE") from error
        timed_out = False
        try:
            try:
                return_code = process.wait(timeout=self.config.timeout_seconds)
            except subprocess.TimeoutExpired as error:
                timed_out = True
                raise VideoRenderError("VIDEO_RENDER_TIMEOUT") from error
        finally:
            self.cleanup_fn(process)
        if timed_out:
            raise VideoRenderError("VIDEO_RENDER_TIMEOUT")
        return return_code

    @staticmethod
    def _exit_error(return_code):
        if return_code == 2:
            return VideoRenderError("VIDEO_INPUT_INVALID")
        if return_code == 3:
            return VideoRenderError("VIDEO_TTS_FAILED", retryable=True)
        if 40 <= return_code <= 42:
            return VideoRenderError("VIDEO_RENDER_FAILED")
        if return_code == 44:
            return VideoRenderError("VIDEO_TOOLCHAIN_UNAVAILABLE")
        if return_code == 45:
            return VideoRenderError("VIDEO_STORAGE_LOW")
        return VideoRenderError(f"VIDEO_RENDER_EXIT_{return_code}")

    def _probe(self, video):
        try:
            job_dir = video.parent
            completed = self.runner.run(
                [
                    "proot-distro", "login", "debian", "--shared-tmp",
                    "--bind", f"{job_dir}:{job_dir}", "--",
                    "ffprobe", "-v", "error", "-show_streams", "-show_format",
                    "-of", "json", str(video),
                ],
                capture_output=True, text=True, timeout=30, check=False,
            )
            data = json.loads(completed.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise VideoRenderError("VIDEO_PROBE_FAILED") from error
        if completed.returncode != 0 or not isinstance(data, dict):
            raise VideoRenderError("VIDEO_PROBE_FAILED")
        return data

    def _validate(self, job_dir):
        video = job_dir / "viral_short.mp4"
        if not video.is_file():
            raise VideoRenderError("VIDEO_OUTPUT_MISSING")
        size = video.stat().st_size
        if size <= 0:
            raise VideoRenderError("VIDEO_OUTPUT_MISSING")
        if size > self.config.max_file_bytes:
            raise VideoRenderError("VIDEO_OUTPUT_TOO_LARGE")
        probe = self._probe(video)
        streams = probe.get("streams")
        if not isinstance(streams, list):
            raise VideoRenderError("VIDEO_PROBE_FAILED")
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        if not video_stream or video_stream.get("codec_name") != "h264":
            raise VideoRenderError("VIDEO_CODEC_INVALID")
        if not any(s.get("codec_type") == "audio" for s in streams):
            raise VideoRenderError("VIDEO_AUDIO_MISSING")
        if (video_stream.get("width"), video_stream.get("height")) != (
            self.config.width, self.config.height
        ):
            raise VideoRenderError("VIDEO_DIMENSIONS_INVALID")
        fps = _frame_rate(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
        if fps not in ALLOWED_FPS:
            raise VideoRenderError("VIDEO_FPS_INVALID")
        try:
            duration = float((probe.get("format") or {}).get("duration"))
        except (TypeError, ValueError) as error:
            raise VideoRenderError("VIDEO_DURATION_INVALID") from error
        if not 25 <= duration <= 45:
            raise VideoRenderError("VIDEO_DURATION_INVALID")
        if not _has_faststart(video):
            raise VideoRenderError("VIDEO_FASTSTART_MISSING")
        return {
            "sha256": _sha256_file(video),
            "duration": duration,
            "fps": fps,
            "size": size,
        }

    def _execute(self, job_dir):
        started = time.monotonic()
        retried_tts = False
        self._wake_lock()
        try:
            for attempt in range(2):
                return_code = self._run_attempt(job_dir)
                if return_code == 0:
                    return time.monotonic() - started, retried_tts
                if return_code == 3 and attempt == 0:
                    retried_tts = True
                    self.sleep_fn(self.config.tts_retry_backoff_seconds)
                    continue
                raise self._exit_error(return_code)
        finally:
            self._wake_unlock()
        raise VideoRenderError("VIDEO_RENDER_FAILED")

    def _success(self, candidate_id, job_dir, input_hash, render_seconds, retried_tts):
        media = self._validate(job_dir)
        quality_report = None
        if self.config.visual_qa:
            from video.quality_assurance import validate_video_file
            quality_report = validate_video_file(
                job_dir / "viral_short.mp4", job_dir=job_dir,
                runner=self.runner, proot=True,
                expected_candidate_id=candidate_id,
            )
            _atomic_json(job_dir / "quality_report.json", quality_report)
            if quality_report["status"] != "PASS":
                raise VideoRenderError("VIDEO_QUALITY_FAILED")
        build_report = _load_json(job_dir / "render_report.json", {})
        if not isinstance(build_report, dict):
            build_report = {}
        fallbacks = list(build_report.get("fallbacks_used") or [])
        if retried_tts:
            fallbacks.append("tts_retry")
        report = {
            **build_report,
            "status": "OK",
            "exit_code": 0,
            **media,
            "render_seconds": round(render_seconds, 3),
            "input_hash": input_hash,
            "tts_engine": build_report.get("tts_engine"),
            "fallbacks_used": fallbacks,
            "quality_report_path": str(job_dir / "quality_report.json") if quality_report else None,
        }
        _atomic_json(job_dir / "render_report.json", report)
        return RenderResult(
            candidate_id=candidate_id, status="OK", job_dir=str(job_dir),
            video_path=str(job_dir / "viral_short.mp4"),
            render_seconds=report["render_seconds"],
            tts_engine=report["tts_engine"], fallbacks_used=fallbacks,
            input_hash=input_hash, **media,
        )

    def _failure(self, candidate_id, job_dir, input_hash, started, error):
        elapsed = time.monotonic() - started
        try:
            self._event(
                job_dir, candidate_id, "failed", started,
                error_code=error.code, retryable=error.retryable,
            )
            if input_hash is not None:
                previous = _load_json(job_dir / "render_report.json", {})
                if not isinstance(previous, dict):
                    previous = {}
                _atomic_json(job_dir / "render_report.json", {
                    **previous,
                    "status": "FAILED",
                    "exit_code": previous.get("exit_code") if previous.get("status") == "FAILED" else 1,
                    "error_code": error.code,
                    "retryable": error.retryable,
                    "render_seconds": round(elapsed, 3),
                    "input_hash": input_hash,
                })
        except OSError:
            pass
        return RenderResult(
            candidate_id=candidate_id, status="FAILED", job_dir=str(job_dir),
            render_seconds=round(elapsed, 3), input_hash=input_hash,
            error_code=error.code, retryable=error.retryable,
        )

    def render(self, candidate, hero_path):
        started = time.monotonic()
        try:
            candidate_id = _candidate_id(candidate)
        except VideoRenderError as error:
            return RenderResult(
                candidate_id="unknown", status="FAILED", job_dir="",
                error_code=error.code,
            )
        job_dir = self.config.jobs_root / candidate_id
        input_hash = None
        try:
            job_dir.mkdir(parents=True, exist_ok=True)
            with self._render_lock():
                self._event(job_dir, candidate_id, "prepare", started)
                self._prepare_inputs(candidate, hero_path)
                input_hash = self._input_hash(job_dir)
                reused = self._reuse(candidate_id, job_dir, input_hash)
                if reused is not None:
                    self._event(job_dir, candidate_id, "reuse", started, status="REUSED")
                    return reused
                self._event(job_dir, candidate_id, "preflight", started)
                self._preflight(job_dir)
                self._event(job_dir, candidate_id, "execute", started)
                render_seconds, retried_tts = self._execute(job_dir)
                self._event(job_dir, candidate_id, "validate", started)
                result = self._success(
                    candidate_id, job_dir, input_hash, render_seconds, retried_tts,
                )
                self._event(job_dir, candidate_id, "complete", started, status="OK")
                return result
        except VideoPackageError as package_error:
            error = VideoRenderError(package_error.code)
        except VideoRenderError as render_error:
            error = render_error
        except Exception:
            # Unexpected operational errors are still returned as typed failures.
            error = VideoRenderError("VIDEO_RENDER_FAILED")
        return self._failure(candidate_id, job_dir, input_hash, started, error)


def render_video(candidate, hero_path, **dependencies):
    """Build and render one candidate; never imports or invokes publishing code."""
    environ = dependencies.pop("environ", None)
    if environ is None:
        environ = secrets_loader.load_public_environment()
    config = dependencies.pop("config", None) or RenderConfig.from_environ(environ)
    service = RenderService(config, environ=environ, **dependencies)
    return service.render(candidate, hero_path)
