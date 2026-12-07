"""Stage definitions (design sections 5 and 16).

A stage is a function from input artifacts to output artifacts. It reads only its context:
the run clock and RNG from `RunContext`, its dependencies' output directories, and (for
research and liveness) the gateway. It writes canonical files into its own directory.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from careerseer.context import RunContext
from careerseer.gateway import Gateway

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_DIRECTORY = re.compile(r"^[0-9]{2}_[a-z0-9_]+$")


@dataclass(frozen=True, slots=True)
class StageResult:
    """What a stage reports besides its files."""

    warnings: tuple[str, ...] = ()
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class StageContext:
    """Everything one stage invocation may use."""

    run: RunContext
    out_dir: Path
    inputs: Mapping[str, Path]
    gateway: Gateway | None = None

    def input_path(self, stage: str, name: str) -> Path:
        """Return the path of artifact `name` written by dependency `stage`."""
        if stage not in self.inputs:
            raise KeyError(f"stage {stage!r} is not a declared dependency")
        return self.inputs[stage] / name

    def output_path(self, name: str) -> Path:
        """Return the path for this stage's artifact `name`."""
        if not name or name.startswith(("/", "\\")) or ".." in Path(name).parts:
            raise ValueError(f"invalid artifact name {name!r}")
        return self.out_dir / name

    def require_gateway(self) -> Gateway:
        """Return the gateway; network stages always get one."""
        if self.gateway is None:
            raise RuntimeError("this stage needs the gateway")
        return self.gateway


StageFn = Callable[[StageContext], StageResult | None]


@dataclass(frozen=True, slots=True)
class Stage:
    """One node of the stage graph.

    Attributes:
        name: Stage name, for example `"score"`.
        directory: Output directory inside the run, for example `"03_score"`.
        version: Logic version; bump it whenever the stage's output for the same inputs
            changes, so memoised results are not reused.
        run: The stage function.
        depends_on: Names of stages whose artifacts this stage reads.
        config_sections: Top-level config sections the stage reads (part of its fingerprint).
        uses_clock: The stage reads the run clock, so `as_of` is part of its fingerprint.
        uses_network: The stage fetches through the gateway. Network stages are not
            memoised automatically, because their result depends on what the outside world
            returns; they are reused only when a run starts after them (`from_stage`).
    """

    name: str
    directory: str
    version: str
    run: StageFn
    depends_on: tuple[str, ...] = ()
    config_sections: tuple[str, ...] = ()
    uses_clock: bool = True
    uses_network: bool = False

    def __post_init__(self) -> None:
        if _NAME.fullmatch(self.name) is None:
            raise ValueError(f"invalid stage name {self.name!r}")
        if _DIRECTORY.fullmatch(self.directory) is None:
            raise ValueError(f"invalid stage directory {self.directory!r} (use NN_name)")
        if not self.version:
            raise ValueError("a stage needs a version")
