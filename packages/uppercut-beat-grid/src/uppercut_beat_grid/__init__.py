"""Beat grids: detect them, build them, align cuts to them, and render a bed on one."""

from .align import AlignReport, ChanceReport, CutResult, align, chance, cut_times, snap_cuts, variety
from .audio import read_audio, write_wav24
from .bed import Bed, generate_bed, parse_sections, write_bed
from .detect import DRIFT_MS, detect, drift, fit_tempo, fit_tempo_librosa, grid_from_detection, onset_envelope, pick_downbeat_phase
from .events import EventResult, check_events, read_events
from .grid import beat_times, frame_index, load_grid, make_grid, save_grid, snap_to_grid, with_half_beats
from .numba_cache import prepare_numba_cache
from .rhythm import HIT_WEIGHTS, metric_weight, plan_cuts, weigh_hits
from .sections import tempo_sections

__all__ = [
    "DRIFT_MS",
    "HIT_WEIGHTS",
    "AlignReport",
    "Bed",
    "ChanceReport",
    "CutResult",
    "EventResult",
    "align",
    "beat_times",
    "chance",
    "check_events",
    "cut_times",
    "detect",
    "drift",
    "fit_tempo",
    "fit_tempo_librosa",
    "frame_index",
    "generate_bed",
    "grid_from_detection",
    "load_grid",
    "make_grid",
    "metric_weight",
    "onset_envelope",
    "parse_sections",
    "pick_downbeat_phase",
    "plan_cuts",
    "prepare_numba_cache",
    "read_audio",
    "read_events",
    "save_grid",
    "snap_cuts",
    "snap_to_grid",
    "tempo_sections",
    "variety",
    "weigh_hits",
    "with_half_beats",
    "write_bed",
    "write_wav24",
]
__version__ = "1.3.1"
