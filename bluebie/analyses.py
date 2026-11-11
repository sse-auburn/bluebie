"""Saved analyses: history, counts at any threshold, CSV export and usage statistics."""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import defer

from .auth import Actor, record_event
from .db import Analysis, AuditLog, User, get_sessionmaker, utcnow

DEFAULT_CONF = 0.40


# ------------------------------------------------------------------ encoding

def pack_detections(raw: dict) -> bytes:
    buf = io.BytesIO()
    np.savez_compressed(
        buf,
        boxes=raw["boxes"].astype(np.float32),
        scores=raw["scores"].astype(np.float32),
        labels=raw["labels"].astype(np.int8),
    )
    return buf.getvalue()


def unpack_detections(blob: bytes) -> dict:
    with np.load(io.BytesIO(blob)) as z:
        return {
            "boxes": z["boxes"].astype(np.float32),
            "scores": z["scores"].astype(np.float32),
            "labels": z["labels"].astype(int),
        }


def counts_at(raw: dict, conf: float) -> tuple[int, int]:
    keep = raw["scores"] >= (conf - 1e-9)   # same rule as the live view
    labels = raw["labels"][keep]
    return int((labels == 0).sum()), int((labels == 1).sum())


# ------------------------------------------------------------------ write

def save(actor: Actor, filename: str, width: int, height: int, seconds: float,
         raw: dict, preview_jpeg: bytes, preview_scale: float) -> int:
    green, ripe = counts_at(raw, DEFAULT_CONF)
    with get_sessionmaker().begin() as s:
        a = Analysis(
            user_id=actor.id,
            user_email=actor.email,
            filename=filename[:255],
            width=width,
            height=height,
            seconds=round(seconds, 2),
            default_conf=DEFAULT_CONF,
            n_green=green,
            n_ripe=ripe,
            detections=pack_detections(raw),
            preview_jpeg=preview_jpeg,
            preview_scale=preview_scale,
        )
        s.add(a)
        s.flush()
        analysis_id = a.id
    record_event("analysis", actor, filename,
                 f"#{analysis_id} {width}x{height}px, {green}+{ripe} berries @{DEFAULT_CONF}, {seconds:.1f}s")
    return analysis_id


def delete_analyses(actor: Actor, ids: list[int], is_admin: bool) -> int:
    """Users may delete their own analyses; admins may delete any."""
    if not ids:
        return 0
    with get_sessionmaker().begin() as s:
        q = delete(Analysis).where(Analysis.id.in_(ids))
        if not is_admin:
            q = q.where(Analysis.user_id == actor.id)
        n = s.execute(q).rowcount or 0
    if n:
        record_event("analysis_deleted", actor, None, f"{n} analysis record(s): {ids[:20]}")
    return n


# ------------------------------------------------------------------ read

@dataclass
class Row:
    id: int
    created_at: datetime
    user_email: str
    filename: str
    width: int
    height: int
    raw: dict


def list_analyses(user_id: int | None, since: datetime | None = None,
                  until: datetime | None = None, limit: int = 1000) -> list[Row]:
    """user_id=None lists everybody's (admin view). Previews are not loaded."""
    with get_sessionmaker()() as s:
        q = (select(Analysis).options(defer(Analysis.preview_jpeg))
             .order_by(Analysis.created_at.desc()).limit(limit))
        if user_id is not None:
            q = q.where(Analysis.user_id == user_id)
        if since:
            q = q.where(Analysis.created_at >= since)
        if until:
            q = q.where(Analysis.created_at < until)
        return [
            Row(a.id, a.created_at, a.user_email, a.filename, a.width, a.height,
                unpack_detections(a.detections))
            for a in s.scalars(q)
        ]


def get_preview(analysis_id: int, user_id: int | None) -> tuple[bytes, float] | None:
    with get_sessionmaker()() as s:
        a = s.get(Analysis, analysis_id)
        if a is None or (user_id is not None and a.user_id != user_id):
            return None
        return a.preview_jpeg, a.preview_scale


def to_csv_rows(rows: list[Row], conf: float) -> list[dict]:
    out = []
    for r in rows:
        g, rp = counts_at(r.raw, conf)
        out.append({
            "Date (UTC)": r.created_at.strftime("%Y-%m-%d %H:%M"),
            "User": r.user_email,
            "Image": r.filename,
            "Width px": r.width,
            "Height px": r.height,
            "Confidence": round(conf, 2),
            "Immature": g,
            "Mature": rp,
            "Total": g + rp,
        })
    return out


# ------------------------------------------------------------------ statistics (admin dashboard)

def _day(col):
    return func.date(col)


def usage_stats(days: int) -> dict:
    since = utcnow() - timedelta(days=days)
    with get_sessionmaker()() as s:
        per_day = s.execute(
            select(_day(Analysis.created_at), func.count(), func.sum(Analysis.n_green), func.sum(Analysis.n_ripe))
            .where(Analysis.created_at >= since)
            .group_by(_day(Analysis.created_at))
        ).all()

        logins = s.execute(
            select(_day(AuditLog.created_at), AuditLog.action, func.count())
            .where(AuditLog.created_at >= since,
                   AuditLog.action.in_(["login", "login_failed", "login_blocked"]))
            .group_by(_day(AuditLog.created_at), AuditLog.action)
        ).all()

        active_users = s.scalar(
            select(func.count(func.distinct(Analysis.user_email))).where(Analysis.created_at >= since)
        )

        top_users = s.execute(
            select(Analysis.user_email, func.count(), func.sum(Analysis.n_green + Analysis.n_ripe),
                   func.max(Analysis.created_at))
            .where(Analysis.created_at >= since)
            .group_by(Analysis.user_email)
            .order_by(func.count().desc())
            .limit(10)
        ).all()

        avg_seconds = s.scalar(select(func.avg(Analysis.seconds)).where(Analysis.created_at >= since))

        accounts = s.scalar(select(func.count()).select_from(User))
        all_time = s.scalar(select(func.count()).select_from(Analysis))

    return {
        "since": since,
        "per_day": [(str(d), n, int(g or 0), int(r or 0)) for d, n, g, r in per_day],
        "logins": [(str(d), a, n) for d, a, n in logins],
        "active_users": active_users or 0,
        "top_users": [(e, n, int(b or 0), last) for e, n, b, last in top_users],
        "avg_seconds": float(avg_seconds or 0),
        "accounts": accounts or 0,
        "all_time_analyses": all_time or 0,
    }
