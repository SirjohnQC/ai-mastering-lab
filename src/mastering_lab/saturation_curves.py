"""The app's saturation transfer curves, dependency-free so the pre-master stand-ins can
use them without importing the preview/mastering chain (moved from album_saturation_preview).
"""


def _shape(x, style, drive):
    import numpy as np
    if style == 'tape':
        # Symmetric tanh: soft saturation with comparatively few upper partials.
        y=np.tanh(x*(1.0+.8*drive))
        return y/np.tanh(1.0+.8*drive)
    if style == 'tube':
        # Mild asymmetric curve generates some even-harmonic content.
        shift=0.14*drive
        gain=1.0+drive
        return (np.tanh(gain*(x+shift))-np.tanh(gain*shift))/gain
    # Cubic continuous soft knee. Avoid hard clipping discontinuity.
    z=np.clip(x*(1.0+.65*drive),-1.0,1.0)
    return z-z**3/3
