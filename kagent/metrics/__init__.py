"""度量层（Area 3 置信度校准 + Area 7 信号可操作化）。"""

from kagent.metrics.calibration import (
    MIN_SAMPLES,
    BinStat,
    Calibrator,
    CalibrationStore,
    bin_confidences,
    calibration_status,
    calibrate,
    compute_ece,
    fit_calibrator,
)
from kagent.metrics.confidence_translate import (
    ConfidenceLabel,
    translate_confidence,
)
from kagent.metrics.evidence_render import render_evidence

__all__ = [
    # Area 3
    "MIN_SAMPLES",
    "BinStat",
    "Calibrator",
    "CalibrationStore",
    "bin_confidences",
    "calibration_status",
    "calibrate",
    "compute_ece",
    "fit_calibrator",
    # Area 7
    "ConfidenceLabel",
    "translate_confidence",
    "render_evidence",
]
