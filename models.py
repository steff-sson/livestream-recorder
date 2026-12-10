from __future__ import annotations

import datetime
import os
from pathlib import Path

from sqlalchemy import Float, ForeignKey, Integer, Text, create_engine, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# LIVESTREAM_DB_PATH überschreibt den Pfad (Smoke-Tests nutzen eine eigene DB).
DB_FILE = Path(os.environ.get("LIVESTREAM_DB_PATH") or Path(__file__).parent / "data" / "livestream.db")
ASYNC_DATABASE_URL = "sqlite+aiosqlite:///" + str(DB_FILE)
SYNC_DATABASE_URL = "sqlite:///" + str(DB_FILE)
DATABASE_URL = ASYNC_DATABASE_URL


class Base(DeclarativeBase):
    pass


class Recording(Base):
    __tablename__ = "recordings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    start_time: Mapped[str | None] = mapped_column(Text, default=None)
    duration: Mapped[int | None] = mapped_column(Integer, default=None)
    trigger_words: Mapped[str | None] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, default="scheduled")
    file_path: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[str] = mapped_column(
        Text, server_default=func.now()
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)

    segments: Mapped[list[Segment]] = relationship(back_populates="recording")
    clips: Mapped[list[Clip]] = relationship(back_populates="recording")


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(ForeignKey("recordings.id"))
    start_sec: Mapped[float] = mapped_column(Float)
    end_sec: Mapped[float] = mapped_column(Float)
    text: Mapped[str | None] = mapped_column(Text, default=None)

    recording: Mapped[Recording] = relationship(back_populates="segments")


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recording_id: Mapped[int] = mapped_column(ForeignKey("recordings.id"))
    trigger_word: Mapped[str | None] = mapped_column(Text, default=None)
    start_sec: Mapped[float] = mapped_column(Float)
    end_sec: Mapped[float] = mapped_column(Float)
    start_display: Mapped[str | None] = mapped_column(Text, default=None)
    end_display: Mapped[str | None] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, default="proposed")
    llm_reason: Mapped[str | None] = mapped_column(Text, default=None)
    file_path: Mapped[str | None] = mapped_column(Text, default=None)

    recording: Mapped[Recording] = relationship(back_populates="clips")


async def init_db() -> None:
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


async def get_db():
    engine = create_async_engine(DATABASE_URL)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()
