"""Versioned public contracts; nested models are also privacy allowlists."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from query_options import LANGUAGES, MODES, QueryOptions

Mode = Literal[*MODES]
Language = Literal[*LANGUAGES]
Source = Literal["UniProt", "Europe PMC", "Ollama"]
Count = Annotated[int, Field(strict=True, ge=0)]
Duration = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class PublicModel(BaseModel):
    """Projection, not pass-through: unknown fields are excluded at every typed level."""

    model_config = ConfigDict(extra="ignore", strict=True, allow_inf_nan=False)


class QueryRequest(PublicModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    question: str = Field(min_length=1, max_length=4000)
    protein: str = Field(min_length=1, max_length=128)
    mode: Mode = QueryOptions.mode
    language: Language = QueryOptions.language
    model: str | None = Field(default=None, min_length=1, max_length=128,
                              description="Server default when null; must be administratively allowed.")
    max_tokens: int = Field(default=QueryOptions.max_tokens, ge=1, le=4096)
    limit: int = Field(default=QueryOptions.limit, ge=1, le=50)
    top_k: int = Field(default=QueryOptions.top_k, ge=1, le=20)
    abstracts_only: bool = QueryOptions.abstracts_only

    @field_validator("question", "protein", "model")
    @classmethod
    def usable_text(cls, value):
        if value is not None:
            if not value.strip():
                raise ValueError("Text must not be blank")
            try:
                value.encode("utf-8")
            except UnicodeError:
                raise ValueError("Text must be valid UTF-8") from None
        return value

    def options(self, settings, *, stream=False):
        values = self.model_dump(exclude={"model"})
        return QueryOptions(**values, model=self.model or settings.default_model, stream=stream,
                            endpoint=settings.ollama_url, timeout=settings.timeout,
                            document_timeout=settings.document_timeout,
                            uniprot_timeout=settings.uniprot_timeout, cache_config=settings.cache)


class ResolvedProtein(PublicModel):
    accession: str
    name: str
    gene: str
    organism: str
    reviewed: bool
    url: str


class ProteinIdentity(PublicModel):
    input: str
    resolved: ResolvedProtein | None


class Provenance(PublicModel):
    operation_id: str
    source: Source
    data_origin: Literal["network", "cache_fresh", "cache_stale"] | None
    fetched_at: str | None
    age_seconds: Duration | None
    stale: bool
    content_sha256: str | None


class Identifiers(PublicModel):
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None


class SourceRecord(PublicModel):
    source: str
    identifier: str
    url: str
    identifiers: Identifiers


class ContentSelection(PublicModel):
    requested: str
    selected: str
    reason: str


class DocumentaryReference(PublicModel):
    id: str
    source: Literal["Europe PMC"]
    identifier: str
    title: str | None
    authors: str | None
    year: str | None
    url: str
    content_type: str
    doi: str | None
    provenance: list[Provenance]
    identifiers: Identifiers
    source_records: list[SourceRecord]
    content_selection: ContentSelection


class StructuredReference(PublicModel):
    id: str
    source: Literal["UniProt"]
    url: str
    field: str
    provenance: list[Provenance]


Reference = Annotated[DocumentaryReference | StructuredReference, Field(discriminator="source")]


class DocumentaryEvidence(PublicModel):
    reference_id: str
    text: str
    score: float  # Cosine scores are not calibrated confidence values.


class StructuredEvidence(PublicModel):
    reference_id: str
    category: str
    value: str
    field: str
    evidence: list[dict[str, JsonValue]]


class RetrievalOperation(PublicModel):
    operation_id: str
    source: Source
    operation: str
    outcome: str | None
    data_origin: str | None
    fetched_at: str | None
    age_seconds: Duration | None
    stale: bool
    content_sha256: str | None
    duration_seconds: Duration | None
    retry_wait_duration_seconds: Duration | None
    unavailable_reason: str | None


class DeduplicationGroup(PublicModel):
    record_indices: list[Count]
    identifiers: dict[str, list[str]]


class Deduplication(PublicModel):
    records_received: Count
    publications_retained: Count
    duplicates_removed: Count
    groups: list[DeduplicationGroup]
    conflicts: list[DeduplicationGroup]


class StructuredStatistics(PublicModel):
    annotations_retrieved: Count
    annotations_by_category: dict[str, Count]


class RetrievalStatistics(PublicModel):
    documentary: dict[str, Count | None] | None
    structured: StructuredStatistics | None


class Omissions(PublicModel):
    structured: Count | None
    documentary: Count | None


class Retrieval(PublicModel):
    structured: list[StructuredEvidence]
    documentary: list[DocumentaryEvidence]
    operations: list[RetrievalOperation]
    deduplication: Deduplication | None
    statistics: RetrievalStatistics | None
    omissions: Omissions


class GenerationConfiguration(PublicModel):
    language: Language
    timeout_seconds: Duration
    stream: bool
    think: Literal[False]
    num_predict: Count


class DocumentaryConfiguration(PublicModel):
    timeout_seconds: Duration
    limit: Count
    top_k: Count
    abstracts_only: bool
    chunk_size_characters: Count


class StructuredConfiguration(PublicModel):
    timeout_seconds: Duration


class CacheConfiguration(PublicModel):
    enabled: bool
    refresh: bool
    ttl_seconds: Duration
    allow_stale: bool
    format_version: Count


class SourcePolicy(PublicModel):
    max_attempts: Count
    delays_seconds: list[Duration]
    retry_statuses: list[Count]
    retry_after_cap_seconds: Duration


class SourceRequests(PublicModel):
    policy: str
    sources: dict[str, SourcePolicy]


class Configuration(PublicModel):
    generation: GenerationConfiguration
    documentary: DocumentaryConfiguration | None
    structured: StructuredConfiguration | None
    cache: CacheConfiguration
    source_requests: SourceRequests | None
    prompt_budget_characters: Count | None = None
    budget_includes_language_instruction: bool | None = None


class GenerationModel(PublicModel):
    requested: str
    reported: str | None


class EncodingContract(PublicModel):
    version: Count
    backend: str
    max_seq_length: Count
    normalize_embeddings: bool
    convert_to_numpy: bool
    dtype: str
    prefixes: list[str]
    sentence_transformers: str
    transformers: str
    torch: str
    tokenizers: str


class EmbeddingProvenance(PublicModel):
    method: str
    resolved: bool
    loaded_verification: str
    vectors_reused_without_loading: bool
    integrity: str


class EmbeddingModel(PublicModel):
    name: str
    used: bool
    revision: str | None
    encoding: EncodingContract | None
    loaded: bool | None
    provenance: EmbeddingProvenance | None


class Models(PublicModel):
    generation: GenerationModel
    embeddings: EmbeddingModel | None


class GenerationMetrics(PublicModel):
    total_duration_seconds: Duration | None
    load_duration_seconds: Duration | None
    prompt_eval_duration_seconds: Duration | None
    prompt_eval_count: Count | None
    eval_duration_seconds: Duration | None
    eval_count: Count | None
    tokens_per_second: Duration | None
    done_reason: str | None
    time_to_first_token_seconds: Duration | None


class CacheMetrics(PublicModel):
    counters: dict[str, dict[str, Count]]
    durations_seconds: dict[str, Duration | None]
    stale_entries_used: Count
    avoided: dict[str, Count]
    estimated_saved_duration_seconds: None


class MemoryMetrics(PublicModel):
    scope: Literal["current_python_process_rss_snapshots"]
    python_rss_max_observed_bytes: Count | None


class Metrics(PublicModel):
    pipeline_duration_seconds: Duration
    preflight_duration_seconds: Duration | None
    time_to_first_response_seconds: Duration | None
    generation: GenerationMetrics | None
    stage_durations_seconds: dict[str, Duration | None]
    cache: CacheMetrics
    retry_wait_duration_seconds: Duration | None
    memory: MemoryMetrics
    context_characters: Count | None
    prompt_characters: Count | None
    hybrid_prompt_characters: Count | None


class DegradationEvent(PublicModel):
    kind: str
    source: Source | None
    operation_id: str | None
    reason: str | None
    fetched_at: str | None
    age_seconds: Duration | None


class Degradation(PublicModel):
    active: bool
    events: list[DegradationEvent]


class Warning(PublicModel):
    code: str
    source: Source | None = None


class QueryResult(PublicModel):
    schema_version: Literal["1.0"]
    experiment_id: str
    timestamp: str
    status: Literal["completed", "no_evidence"]
    question: str
    mode: Mode
    protein: ProteinIdentity
    configuration: Configuration
    models: Models
    retrieval: Retrieval
    context: str | None
    prompt: str | None
    answer: str | None
    references: list[Reference]
    metrics: Metrics
    degradation: Degradation
    warnings: list[Warning]

    @field_validator("timestamp")
    @classmethod
    def utc_timestamp(cls, value):
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise ValueError("Result timestamp must have UTC timezone")
        return value

    @model_validator(mode="after")
    def coherent_result(self):
        evidence = self.retrieval.structured + self.retrieval.documentary
        if self.status == "no_evidence":
            if (self.answer is not None or self.context is not None or self.prompt is not None
                    or self.metrics.generation is not None or evidence or self.mode == "direct"):
                raise ValueError("Invalid no-evidence outcome")
        elif self.answer is None or self.prompt is None or self.metrics.generation is None:
            raise ValueError("A completed result requires generation")
        ids = [reference.id for reference in self.references]
        if len(set(ids)) != len(ids) or any(item.reference_id not in ids for item in evidence):
            raise ValueError("Evidence must reference unique supplied citations")
        if self.degradation.active != bool(self.degradation.events):
            raise ValueError("Degradation state must match its events")
        return self


class Delivery(PublicModel):
    provider: Literal["live", "replay"]


class QueryResponse(PublicModel):
    api_version: Literal["1"] = "1"
    delivery: Delivery
    result: QueryResult


class ErrorDetail(PublicModel):
    location: list[str | int]
    kind: str


class APIError(PublicModel):
    code: str
    message: str
    source: Source | None = None
    retryable: bool = False
    details: list[ErrorDetail] = Field(default_factory=list)


class ErrorResponse(PublicModel):
    api_version: Literal["1"] = "1"
    experiment_id: str | None = None
    error: APIError


class ModeCapability(PublicModel):
    mode: Mode
    sources: list[Source]


class StreamingCapability(PublicModel):
    available: bool
    media_type: Literal["application/x-ndjson"] = "application/x-ndjson"
    events: list[str]


class CapabilitiesResponse(PublicModel):
    api_version: Literal["1"] = "1"
    result_schema_version: Literal["1.0"] = "1.0"
    software_version: str
    modes: list[ModeCapability]
    languages: list[Language]
    default_model: str
    allowed_models: list[str]
    model_availability: Literal["not_checked"] = "not_checked"
    max_concurrent_experiments: Literal[1] = 1
    queue_enabled: Literal[False] = False
    streaming: StreamingCapability
    request_schema: dict[str, JsonValue]
    parameter_applicability: dict[str, list[Mode]]


class StageProgress(PublicModel):
    stage: str
    state: Literal["started", "finished"]
    duration_seconds: Duration | None = None
    outcome: Literal["returned", "error_or_interruption"] | None = None


class StreamEnvelope(PublicModel):
    event_schema_version: Literal["1.0"] = "1.0"
    experiment_id: str
    sequence: Annotated[int, Field(strict=True, ge=1)]
    timestamp: str


class StartedData(PublicModel):
    mode: Mode
    api_version: Literal["1"] = "1"
    result_schema_version: Literal["1.0"] = "1.0"


class StartedEvent(StreamEnvelope):
    type: Literal["started"]
    data: StartedData


class ProgressEvent(StreamEnvelope):
    type: Literal["progress"]
    data: StageProgress


class ChunkData(PublicModel):
    text: str


class ChunkEvent(StreamEnvelope):
    type: Literal["chunk"]
    data: ChunkData


class CompletedEvent(StreamEnvelope):
    type: Literal["completed"]
    data: QueryResponse


class StreamErrorData(ErrorResponse):
    http_status: Annotated[int, Field(strict=True, ge=400, le=599)]


class ErrorEvent(StreamEnvelope):
    type: Literal["error"]
    data: StreamErrorData


StreamEvent = Annotated[StartedEvent | ProgressEvent | ChunkEvent | CompletedEvent | ErrorEvent,
                        Field(discriminator="type")]
