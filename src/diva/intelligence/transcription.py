"""Subtitle-first, cache-aware transcription orchestration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import ConflictError, ForbiddenError, NotFoundError, UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, TranscriptId, UserId, UuidFactory
from diva.core.time import Clock
from diva.core.transcripts import Transcript, TranscriptSource
from diva.intelligence.contracts import (
    AudioPreparer,
    SubtitleSource,
    TranscriptChunk,
    TranscriptionProvider,
    TranscriptionRequest,
)
from diva.intelligence.normalization import (
    NormalizedTranscript,
    normalize_chunks,
    transcript_cache_key,
)

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    transcript: Transcript
    cached: bool


class TranscriptionService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        subtitle_sources: Sequence[SubtitleSource],
        audio_preparer: AudioPreparer,
        provider: TranscriptionProvider,
        clock: Clock,
        uuid_factory: UuidFactory,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._subtitle_sources = tuple(subtitle_sources)
        self._audio_preparer = audio_preparer
        self._provider = provider
        self._clock = clock
        self._uuid_factory = uuid_factory

    async def create(
        self,
        input_artifact_id: ArtifactId,
        *,
        operation_id: OperationId,
        owner_user_id: UserId,
        request: TranscriptionRequest,
        preferred_languages: tuple[str, ...] = (),
    ) -> TranscriptionResult:
        artifact = await asyncio.to_thread(
            self._owned_input,
            input_artifact_id,
            operation_id,
            owner_user_id,
        )
        cache_key = transcript_cache_key(
            artifact.checksum,
            provider_id=self._provider.provider_id,
            request=request,
            preferred_languages=preferred_languages,
        )
        cached = await asyncio.to_thread(self._cached, cache_key)
        if cached is not None:
            return TranscriptionResult(cached, True)

        for source in self._subtitle_sources:
            candidate = await source.find(
                artifact,
                preferred_languages=preferred_languages,
            )
            if candidate is None:
                continue
            normalized = normalize_chunks(
                (candidate,),
                self._uuid_factory,
                requested_language=request.language,
            )
            transcript = self._build(
                artifact,
                operation_id,
                owner_user_id,
                cache_key,
                TranscriptSource.SUBTITLES,
                source.source_id,
                "source",
                normalized,
            )
            return TranscriptionResult(await asyncio.to_thread(self._persist, transcript), False)

        async with self._audio_preparer.open(artifact) as prepared:
            chunks = await self._provider.transcribe(prepared, request)
        normalized = normalize_chunks(
            chunks,
            self._uuid_factory,
            requested_language=request.language,
        )
        transcript = self._build(
            artifact,
            operation_id,
            owner_user_id,
            cache_key,
            TranscriptSource.PROVIDER,
            self._provider.provider_id,
            request.model,
            normalized,
        )
        return TranscriptionResult(await asyncio.to_thread(self._persist, transcript), False)

    async def create_from_subtitles(
        self,
        input_artifact_id: ArtifactId,
        subtitle: TranscriptChunk,
        *,
        source_id: str,
        operation_id: OperationId,
        owner_user_id: UserId,
        preferred_languages: tuple[str, ...] = (),
    ) -> TranscriptionResult:
        """Persist an already extracted platform subtitle track without invoking STT."""
        artifact = await asyncio.to_thread(
            self._owned_input,
            input_artifact_id,
            operation_id,
            owner_user_id,
            True,
        )
        request = TranscriptionRequest(model="source")
        cache_key = transcript_cache_key(
            artifact.checksum,
            provider_id=source_id,
            request=request,
            preferred_languages=preferred_languages,
        )
        cached = await asyncio.to_thread(self._cached, cache_key)
        if cached is not None:
            return TranscriptionResult(cached, True)
        normalized = normalize_chunks((subtitle,), self._uuid_factory)
        transcript = self._build(
            artifact,
            operation_id,
            owner_user_id,
            cache_key,
            TranscriptSource.SUBTITLES,
            source_id,
            "source",
            normalized,
        )
        return TranscriptionResult(await asyncio.to_thread(self._persist, transcript), False)

    def _owned_input(
        self,
        artifact_id: ArtifactId,
        operation_id: OperationId,
        owner_user_id: UserId,
        allow_text_subtitles: bool = False,
    ) -> Artifact:
        with self._unit_of_work_factory() as unit_of_work:
            artifact = unit_of_work.artifacts.get(artifact_id)
            operation = unit_of_work.operations.get(operation_id)
        if artifact is None or artifact.is_expired(at=self._clock.now()):
            raise NotFoundError("transcription input does not exist or has expired")
        if operation is None:
            raise NotFoundError("transcription operation does not exist")
        if artifact.owner_user_id != owner_user_id or operation.owner_user_id != owner_user_id:
            raise ForbiddenError("transcription input belongs to another user")
        allowed_kinds = {ArtifactKind.AUDIO, ArtifactKind.VIDEO}
        if allow_text_subtitles:
            allowed_kinds.add(ArtifactKind.TEXT)
        if artifact.kind not in allowed_kinds:
            raise UnsupportedInputError("transcription requires audio or video")
        return artifact

    def _cached(self, cache_key: str) -> Transcript | None:
        with self._unit_of_work_factory() as unit_of_work:
            return unit_of_work.transcripts.get_by_cache_key(cache_key)

    def _build(
        self,
        artifact: Artifact,
        operation_id: OperationId,
        owner_user_id: UserId,
        cache_key: str,
        source: TranscriptSource,
        provider: str,
        model: str,
        normalized: NormalizedTranscript,
    ) -> Transcript:
        return Transcript(
            TranscriptId.new(self._uuid_factory),
            operation_id,
            artifact.id,
            owner_user_id,
            artifact.checksum,
            cache_key,
            source,
            normalized.language,
            provider,
            model,
            normalized.duration_ms,
            normalized.billed_duration_ms,
            normalized.cost_microunits,
            self._clock.now(),
            normalized.segments,
        )

    def _persist(self, transcript: Transcript) -> Transcript:
        try:
            with self._unit_of_work_factory() as unit_of_work:
                unit_of_work.transcripts.add(transcript)
                unit_of_work.commit()
            return transcript
        except ConflictError:
            cached = self._cached(transcript.cache_key)
            if cached is None:
                raise
            return cached
