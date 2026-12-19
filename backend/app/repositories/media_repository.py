from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.models import MediaAsset
from app.repositories.session_repository import RepositoryError


def create_media_asset(
    db: ORMSession,
    *,
    media_id: str,
    session_id: str,
    file_name: str,
    file_type: str,
    storage_type: str,
    storage_key: str,
    file_size: int | None,
    upload_status: str = "pending",
) -> MediaAsset:
    try:
        asset = MediaAsset(
            id=media_id,
            session_id=session_id,
            file_name=file_name,
            file_type=file_type,
            storage_type=storage_type,
            s3_key=storage_key,
            file_size=file_size,
            upload_status=upload_status,
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        return asset
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create media asset record") from exc


def get_media_asset(db: ORMSession, media_id: str) -> MediaAsset | None:
    try:
        return db.scalars(select(MediaAsset).where(MediaAsset.id == media_id)).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve media asset") from exc


def get_session_media_asset(
    db: ORMSession,
    session_id: str,
    media_id: str,
) -> MediaAsset | None:
    try:
        stmt = select(MediaAsset).where(
            MediaAsset.id == media_id,
            MediaAsset.session_id == session_id,
        )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve media asset for session") from exc


def list_media_by_session(db: ORMSession, session_id: str) -> list[MediaAsset]:
    try:
        stmt = (
            select(MediaAsset)
            .where(MediaAsset.session_id == session_id)
            .order_by(MediaAsset.created_at.desc())
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list media assets") from exc


def update_media_upload_state(
    db: ORMSession,
    asset: MediaAsset,
    *,
    upload_status: str,
    file_size: int | None = None,
) -> MediaAsset:
    try:
        asset.upload_status = upload_status
        if file_size is not None:
            asset.file_size = file_size
        db.add(asset)
        db.commit()
        db.refresh(asset)
        return asset
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to update media asset status") from exc


def delete_media_asset(db: ORMSession, asset: MediaAsset) -> None:
    try:
        db.delete(asset)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to delete media asset record") from exc
