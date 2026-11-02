from __future__ import annotations

import builtins
from pathlib import Path
from typing import Any, ClassVar, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from april_common.adapter_pointer import active_adapter_path_from_pointer
from april_common.errors import ConfigError, NotFoundError
from services.april_runtime.schemas import ModelRole

ChatFormat = Literal["generic", "granite", "qwen"]
ArtifactKind = Literal["gguf_file", "colibri_model_directory", "none"]


class UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> Any:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConfigError(f"Duplicate YAML key: {key}")
        value = loader.construct_object(value_node, deep=deep)
        mapping[key] = value
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


class ModelDefinition(BaseModel):
    VALID_BACKENDS: ClassVar[set[str]] = {"llama_cpp", "colibri", "fake", "cloudflare", "hosted"}
    VALID_ROLES: ClassVar[set[str]] = {
        "brain",
        "router",
        "coding",
        "reading",
        "creative",
        "reasoning",
        "system_action",
        "embedding",
    }

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    path: Path
    backend: str
    artifact_kind: ArtifactKind = "gguf_file"
    colibri_base_url: str | None = None
    colibri_model_name: str | None = None
    colibri_expected_files: list[str] = Field(default_factory=list, max_length=32)
    colibri_tokenizer_path: Path | None = None
    role: ModelRole
    threads: int = Field(gt=0)
    threads_batch: int | None = Field(default=None, gt=0)
    context_size: int = Field(ge=256)
    temperature: float = Field(ge=0, le=2)
    max_output_tokens: int = Field(gt=0)
    keep_loaded: bool = False
    n_gpu_layers: int | None = None
    n_batch: int | None = Field(default=None, gt=0)
    n_ubatch: int | None = Field(default=None, gt=0)
    use_mmap: bool | None = None
    use_mlock: bool | None = None
    flash_attn: bool | None = None
    chat_format: ChatFormat | None = None
    idle_unload_seconds: float | None = Field(default=None, gt=0)
    priority: int = 0
    # Optional local LoRA adapter (M15). Applied on top of the base GGUF at
    # load time by the llama_cpp backend; never downloaded automatically.
    adapter_path: Path | None = None
    # Optional operator-supplied conservative resident estimate. When absent,
    # local GGUF bytes are projected with overhead; missing files remain unknown.
    resident_gb: float | None = Field(default=None, gt=0.0)
    prefix_cache_mb: int | None = Field(default=None, ge=0)
    prefix_cache_min_tokens: int = Field(default=128, ge=16)

    @model_validator(mode="before")
    @classmethod
    def _default_artifact_kind(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        backend = normalized.get("backend")
        if "artifact_kind" not in normalized:
            normalized["artifact_kind"] = (
                "colibri_model_directory" if backend == "colibri" else
                "none" if backend == "hosted" else "gguf_file"
            )
        return normalized

    @model_validator(mode="after")
    def _validate_artifact_configuration(self) -> ModelDefinition:
        if self.backend == "hosted" and self.artifact_kind != "none":
            raise ValueError("hosted models must declare artifact_kind=none")
        if self.backend == "cloudflare" and self.artifact_kind != "none":
            raise ValueError("cloudflare models must declare artifact_kind=none")
        if self.backend == "colibri" and self.artifact_kind != "colibri_model_directory":
            raise ValueError("colibri models must use artifact_kind=colibri_model_directory")
        if self.backend == "colibri" and not self.colibri_expected_files:
            raise ValueError("colibri models must declare expected metadata files")
        if self.backend == "llama_cpp" and self.artifact_kind != "gguf_file":
            raise ValueError("llama_cpp models must use artifact_kind=gguf_file")
        if self.backend == "fake" and self.artifact_kind not in {"none", "gguf_file"}:
            raise ValueError("fake models must use artifact_kind=none or gguf_file")
        return self

    @field_validator("backend")
    @classmethod
    def validate_backend(cls, value: str) -> str:
        if value not in cls.VALID_BACKENDS:
            raise ValueError(f"Unknown backend: {value}")
        return value

    @field_validator("colibri_base_url")
    @classmethod
    def validate_colibri_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return value
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
            "127.0.0.1",
            "::1",
            "localhost",
        }:
            raise ValueError("colibri_base_url must use an HTTP loopback host")
        if parsed.username or parsed.password:
            raise ValueError("colibri_base_url must not contain credentials")
        return value.rstrip("/")

    @field_validator("colibri_expected_files")
    @classmethod
    def validate_colibri_expected_files(cls, value: list[str]) -> list[str]:
        for relative in value:
            candidate = Path(relative)
            if not relative or candidate.is_absolute() or ".." in candidate.parts:
                raise ValueError("colibri_expected_files must contain safe relative paths")
        return value

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: Path) -> Path:
        if not str(value):
            raise ValueError("model path is required")
        return value

    def resolved_path(self, root: Path) -> Path:
        expanded = self.path.expanduser()
        if expanded.is_absolute():
            return expanded.resolve(strict=False)
        return (root / expanded).resolve(strict=False)

    def resolved_config_adapter_path(self, root: Path) -> Path | None:
        if self.adapter_path is None:
            return None
        expanded = self.adapter_path.expanduser()
        if expanded.is_absolute():
            return expanded.resolve(strict=False)
        return (root / expanded).resolve(strict=False)

    def resolved_adapter_path(self, root: Path) -> Path | None:
        """Effective adapter path: explicit config override, then fenced pointer."""
        configured = self.resolved_config_adapter_path(root)
        if configured is not None:
            return configured
        return active_adapter_path_from_pointer(root, self.id)

    def projected_resident_gb(self, root: Path, *, overhead_factor: float = 1.25) -> float | None:
        if self.resident_gb is not None:
            return self.resident_gb
        if self.backend in {"fake", "cloudflare", "hosted"}:
            return 0.0
        if self.backend == "colibri":
            # Colibri streams model weights from a directory.  Directory
            # metadata size is not a resident-RAM estimate, so admission must
            # remain conservative until the operator supplies one.
            return None
        try:
            size_gb = self.resolved_path(root).stat().st_size / (1024**3)
        except OSError:
            return None
        prefix_gb = (
            0.0
            if self.role == "embedding" or not self.prefix_cache_mb
            else self.prefix_cache_mb / 1024.0
        )
        return max(0.25, size_gb * overhead_factor) + prefix_gb


class ModelRegistryConfig(BaseModel):
    models: dict[str, ModelDefinition]

    @model_validator(mode="after")
    def validate_model_ids(self) -> ModelRegistryConfig:
        seen: set[str] = set()
        for model in self.models.values():
            if model.id in seen:
                raise ValueError(f"Duplicate model id: {model.id}")
            seen.add(model.id)
        return self


class ModelRegistry:
    def __init__(self, models: dict[str, ModelDefinition], *, root: Path) -> None:
        self._models_by_id = {model.id: model for model in models.values()}
        self.root = root.resolve()

    @classmethod
    def from_file(cls, path: Path, *, root: Path) -> ModelRegistry:
        try:
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
        except ConfigError:
            raise
        except OSError as exc:
            raise ConfigError(f"Unable to read model registry: {path}") from exc
        except yaml.YAMLError as exc:
            raise ConfigError(f"Invalid model registry YAML: {path}") from exc
        try:
            config = ModelRegistryConfig.model_validate(data)
        except ValueError as exc:
            raise ConfigError("Invalid model registry.", {"error": str(exc)}) from exc
        return cls(config.models, root=root)

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, root: Path) -> ModelRegistry:
        try:
            config = ModelRegistryConfig.model_validate(data)
        except ValueError as exc:
            raise ConfigError("Invalid model registry.", {"error": str(exc)}) from exc
        return cls(config.models, root=root)

    def get(self, model_id: str) -> ModelDefinition:
        try:
            return self._models_by_id[model_id]
        except KeyError as exc:
            raise NotFoundError("Model", {"model_id": model_id}) from exc

    def list(self) -> builtins.list[ModelDefinition]:
        return builtins.list(self._models_by_id.values())

    def exists(self, model_id: str) -> bool:
        return model_id in self._models_by_id

    def missing_paths(self) -> builtins.list[str]:
        missing: builtins.list[str] = []
        for model in self.list():
            if not model.resolved_path(self.root).exists():
                missing.append(model.id)
        return missing
