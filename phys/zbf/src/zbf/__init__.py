"""
Zemax Beam Files (ZBF) : lecture, écriture et manipulation du champ électrique transverse d'un faisceau.

    from zbf import ZBF
    zbf = ZBF("faisceau.zbf")
"""

from importlib.metadata import version

from .zbf import ZBF, InceGaussianFit, inceGaussianModes, incePolynomial

__all__ = ["ZBF", "InceGaussianFit", "inceGaussianModes", "incePolynomial"]
__version__ = version("zbf")
