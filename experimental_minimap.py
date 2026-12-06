"""Opt-in, conservative minimap experiments and proposal records."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ExperimentFlags:
    coarse: bool = False
    recovery: bool = False
    continuous: bool = False
    @classmethod
    def from_settings(cls, settings):
        return cls(settings.get('experimental_coarse') is True,
                   settings.get('experimental_recovery') is True,
                   settings.get('experimental_continuous') is True)

def runtime_experiment_flags(settings, *, fast):
    """Coarse search uses the fast tracker only."""
    return ExperimentFlags(coarse=fast and settings.get('experimental_coarse') is True,
                           recovery=fast and settings.get('experimental_recovery') is True,
                           continuous=fast and settings.get('experimental_continuous') is True)


@dataclass(frozen=True)
class ExperimentDiagnostic:
    phase: str
    reason: str
    source: str
    sample: str
    generation: int | None = None
    captured_at: float | None = None
    candidate: tuple | None = None
    candidate_count: int = 0
    scale: float | None = None
    scores: tuple | None = None
    backend: str = ''

def bounded_coarse_proposal(low_res,refine,*,now,next_allowed,epoch,expected_epoch):
    if now<next_allowed or epoch!=expected_epoch:return (),next_allowed
    out=[]
    for candidate in list(low_res())[:3]:
        result=refine(candidate)
        if result is not None:out.append(result)
    return tuple(out[:1]),now+1.
