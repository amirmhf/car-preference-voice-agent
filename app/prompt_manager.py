from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from app.config import get_settings
from app.db import now_iso


def _version_sort_key(version: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", version)
    return tuple(int(n) for n in nums) if nums else (0,)


def list_prompt_versions() -> list[str]:
    settings = get_settings()
    versions = []
    for p in settings.prompts_dir.glob("v*.txt"):
        versions.append(p.stem)
    versions.sort(key=_version_sort_key)
    return versions


def get_latest_prompt_version() -> str:
    versions = list_prompt_versions()
    if not versions:
        raise FileNotFoundError("No prompt files (v*.txt) found in prompts/ directory.")
    return versions[-1]


def load_prompt(version: Optional[str] = None) -> tuple[str, str]:
    settings = get_settings()
    chosen = version or get_latest_prompt_version()
    path = settings.prompts_dir / f"{chosen}.txt"
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return chosen, path.read_text(encoding="utf-8")


def _changelog_path() -> Path:
    return get_settings().prompts_dir / "changelog.json"


def load_changelog() -> list[dict[str, Any]]:
    path = _changelog_path()
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_prompt_version(
    version: str,
    content: str,
    notes: str = "",
    eval_results: Optional[dict[str, bool]] = None,
) -> dict[str, Any]:
    settings = get_settings()
    prompt_path = settings.prompts_dir / f"{version}.txt"
    prompt_path.write_text(content.strip() + "\n", encoding="utf-8")

    changelog = load_changelog()
    prev_evals: dict[str, bool] = {}
    for entry in reversed(changelog):
        if entry.get("version") != version and entry.get("eval_results"):
            prev_evals = entry["eval_results"]
            break

    fixed: list[str] = []
    broke: list[str] = []
    current_evals = eval_results or {}
    if prev_evals and current_evals:
        for case_id, passed_now in current_evals.items():
            if case_id in prev_evals:
                passed_prev = prev_evals[case_id]
                if not passed_prev and passed_now:
                    fixed.append(case_id)
                elif passed_prev and not passed_now:
                    broke.append(case_id)

    new_entry = {
        "version": version,
        "created_at": now_iso(),
        "notes": notes,
        "fixed": fixed,
        "broke": broke,
        "eval_results": current_evals,
    }

    existing_idx = next((i for i, e in enumerate(changelog) if e.get("version") == version), None)
    if existing_idx is not None:
        changelog[existing_idx] = new_entry
    else:
        changelog.append(new_entry)

    _changelog_path().write_text(
        json.dumps(changelog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return new_entry


def update_changelog_evals(version: str, eval_results: dict[str, bool]) -> dict[str, Any]:
    changelog = load_changelog()
    prev_evals: dict[str, bool] = {}
    target_idx = next((i for i, e in enumerate(changelog) if e.get("version") == version), None)

    search_end = target_idx if target_idx is not None else len(changelog)
    for entry in reversed(changelog[:search_end]):
        if entry.get("eval_results"):
            prev_evals = entry["eval_results"]
            break

    fixed: list[str] = []
    broke: list[str] = []
    if prev_evals:
        for case_id, passed_now in eval_results.items():
            if case_id in prev_evals:
                if not prev_evals[case_id] and passed_now:
                    fixed.append(case_id)
                elif prev_evals[case_id] and not passed_now:
                    broke.append(case_id)

    if target_idx is not None:
        changelog[target_idx]["eval_results"] = eval_results
        changelog[target_idx]["fixed"] = fixed
        changelog[target_idx]["broke"] = broke
        entry = changelog[target_idx]
    else:
        entry = {
            "version": version,
            "created_at": now_iso(),
            "notes": "Evaluated prompt version",
            "fixed": fixed,
            "broke": broke,
            "eval_results": eval_results,
        }
        changelog.append(entry)

    _changelog_path().write_text(
        json.dumps(changelog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return entry
