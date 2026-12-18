"""Batched sliding-context segment translation routed through Doc Dao's licensed Server Engine."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from docdao_pdf.config import ProviderConfig, TranslationConfig
from docdao_pdf.glossary import BookMeta
from docdao_pdf.license_client import LicenseClient, RemoteBatchTruncatedError


def read_segments_jsonl(path: Path) -> list[str]:
    """Read deduplicated ordered `src` strings from a `segments.jsonl` file."""
    if not path.is_file():
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        obj = json.loads(line)
        src = str(obj.get("src") or "")
        if src and src not in seen:
            seen.add(src)
            ordered.append(src)
    return ordered


def load_translations_jsonl(path: Path, cfg: TranslationConfig | None = None) -> dict[str, str]:
    """Load previously verified `{src, dst}` translation records for checkpoint resume."""
    _ = cfg
    done: dict[str, str] = {}
    if not path.is_file():
        return done
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            src = str(rec["src"])
            dst = str(rec["dst"]).strip()
        except (ValueError, KeyError, TypeError):
            continue
        if src and dst:
            done[src] = dst
    return done


def _write_jsonl_records(path: Path, records: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    content = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def build_batches(
    segments: list[str],
    pending_indices: list[int],
    *,
    batch_size: int,
    max_batch_chars: int,
) -> list[list[int]]:
    """Group pending segment indices into size- and character-bounded batches."""
    batches: list[list[int]] = []
    cur: list[int] = []
    cur_chars = 0
    for idx in pending_indices:
        slen = len(segments[idx])
        if cur and (len(cur) >= batch_size or cur_chars + slen > max_batch_chars):
            batches.append(cur)
            cur = []
            cur_chars = 0
        cur.append(idx)
        cur_chars += slen
    if cur:
        batches.append(cur)
    return batches


def _translate_batch_adaptive(
    batch_indices: list[int],
    all_segments: list[str],
    book_meta_dict: dict[str, Any],
    remote_client: LicenseClient,
    license_key: str,
    provider_cfg: ProviderConfig,
    cfg: TranslationConfig,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Translate a batch remotely on Doc Dao Server Engine, halving if upstream hits output token caps."""
    first_i, last_i = batch_indices[0], batch_indices[-1]
    ctx_before = [all_segments[i] for i in range(max(0, first_i - 2), first_i)]
    ctx_after = [all_segments[i] for i in range(last_i + 1, min(len(all_segments), last_i + 3))]
    items = [all_segments[idx] for idx in batch_indices]

    try:
        return remote_client.translate_batch(
            license_key,
            provider_cfg,
            items=items,
            context_before=ctx_before,
            context_after=ctx_after,
            book_meta=book_meta_dict,
            max_retries=cfg.max_retries,
            min_length_ratio=cfg.min_length_ratio,
            max_length_ratio=cfg.max_length_ratio,
        )
    except RemoteBatchTruncatedError as exc:
        if len(batch_indices) > 1:
            mid = len(batch_indices) // 2
            p1, f1 = _translate_batch_adaptive(
                batch_indices[:mid], all_segments, book_meta_dict, remote_client, license_key, provider_cfg, cfg
            )
            p2, f2 = _translate_batch_adaptive(
                batch_indices[mid:], all_segments, book_meta_dict, remote_client, license_key, provider_cfg, cfg
            )
            return {**p1, **p2}, [*f1, *f2]
        return {}, [{"src": all_segments[batch_indices[0]], "reason": str(exc)}]


def translate_segments_file(
    segments_jsonl: Path,
    translations_jsonl: Path,
    *,
    book_meta: BookMeta,
    remote_client: LicenseClient,
    license_key: str,
    provider_cfg: ProviderConfig,
    cfg: TranslationConfig,
    failed_jsonl: Path | None = None,
    exclude_sources: set[str] | None = None,
    on_batch_done: Callable[[int, int], None] | None = None,
) -> dict[str, int]:
    """Translate all pending segments in `segments_jsonl` via Doc Dao Server Engine with checkpointing."""
    all_segments = read_segments_jsonl(segments_jsonl)
    done_map = load_translations_jsonl(translations_jsonl, cfg)
    skip = exclude_sources or set()
    pending_indices = [idx for idx, src in enumerate(all_segments) if src not in done_map and src not in skip]
    batches = build_batches(all_segments, pending_indices, batch_size=cfg.batch_size, max_batch_chars=cfg.max_batch_chars)

    lock = threading.Lock()
    all_failures: list[dict[str, Any]] = []
    meta_dict = book_meta.to_dict()

    def _flush_done() -> None:
        ordered = [{"src": s, "dst": done_map[s]} for s in all_segments if s in done_map]
        for s, d in done_map.items():
            if s not in all_segments:
                ordered.append({"src": s, "dst": d})
        _write_jsonl_records(translations_jsonl, ordered)

    if batches:
        workers = max(1, min(cfg.concurrency, len(batches)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [
                pool.submit(
                    _translate_batch_adaptive,
                    b,
                    all_segments,
                    meta_dict,
                    remote_client,
                    license_key,
                    provider_cfg,
                    cfg,
                )
                for b in batches
            ]
            for fut in as_completed(futs):
                passed, fails = fut.result()
                with lock:
                    done_map.update(passed)
                    all_failures.extend(fails)
                    _flush_done()
                    if on_batch_done:
                        on_batch_done(sum(1 for s in all_segments if s in done_map), len(all_segments))
    else:
        _flush_done()
        if on_batch_done and all_segments:
            on_batch_done(sum(1 for s in all_segments if s in done_map), len(all_segments))

    if failed_jsonl is not None:
        if all_failures:
            _write_jsonl_records(failed_jsonl, all_failures)
        else:
            failed_jsonl.unlink(missing_ok=True)

    return {
        "total": len(all_segments),
        "translated": sum(1 for s in all_segments if s in done_map),
        "failed": len(all_failures),
    }
