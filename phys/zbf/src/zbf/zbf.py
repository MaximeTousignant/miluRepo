"""
Zemax Beam File (ZBF) Python Class

This module provides a Python class for reading, writing, and manipulating Zemax Beam Files (ZBF), 
which represent the transverse cross-section of the electric field (E-field) perpendicular to the 
propagation direction (z+).

Longitudinal Components Note:
Zemax Optic Studio assumes TEM propagation in Physical Optics Propagation (POP), meaning there are 
zero field components normal to the plane of interest. It also assumes the light is propagating 
normal to the plane and calculates the H fields based on these assumptions. This approximation 
may break down for rapidly diverging/converging beams; a half-angle of 20 degrees is typically 
used as a guideline, though there is no strict cutoff.

Technical Details:
- The number of sampling points (ny, nx) must be powers of 2. The coord (0, 0) is at index (ny/2, nx/2).
- The Ex and Ey values are defined such that the Ex*Ex + Ey*Ey is in units of watts.

References:
- ZBF Import/Export:
    https://optics.synopsys.com/hc/en-us/articles/23239731653139-ZBF-Import-Export
- Zemax Beam File (ZBF) Binary Format:
    https://ansyshelp.ansys.com/public/account/secured?returnURL=%2Fpublic%2FViews%2FSecured%2FZemax%2Fv251%2Fen%2FOpticStudio_User_Guide%2FOpticStudio_Help%2Ftopics%2FZemax_Beam_File_ZBF_Binary_Format.html
- Comments about Point Spacing and Sampling:
    https://ansyshelp.ansys.com/account/secured?returnURL=%2FViews%2FSecured%2FZemax%2Fv261%2Fen%2FOpticStudio_User_Guide%2FOpticStudio_Help%2Ftopics%2FComments_about_Point_Spacing_and_Sampling.html
- Python Class to open .ZBF file:
    https://community.zemax.com/code-exchange-10/python-class-to-open-zbf-file-4845
"""


from dataclasses import dataclass
from pathlib import Path
import numpy as np
import scipy.interpolate
import scipy.ndimage
import scipy.optimize
from struct import unpack, pack


# ---------------------------------------------------------------------------------------------------------------
# Ince-Gaussian modes
#
# Refs:
#   M. A. Bandres and J. C. Gutiérrez-Vega, "Ince-Gaussian beams", Opt. Lett. 29, 144 (2004)
#   M. A. Bandres and J. C. Gutiérrez-Vega, "Ince-Gaussian modes of the paraxial wave equation and stable
#   resonators", J. Opt. Soc. Am. A 21, 873 (2004)
#
# Elliptic coordinates: x = f cosh(xi) cos(eta), y = f sinh(xi) sin(eta), with foci on the x axis at +-f,
# f = w sqrt(ellipticity / 2) at a plane where the beam radius is w.
# Transverse profile at a plane, curvature and Gouy phase removed:
#   even ('e'):  C_p^m(i xi) C_p^m(eta) exp(-r²/w²),   0 <= m <= p, (p - m) even
#   odd  ('o'):  S_p^m(i xi) S_p^m(eta) exp(-r²/w²),   1 <= m <= p, (p - m) even
# ellipticity -> 0 gives Laguerre-Gaussian modes, ellipticity -> inf gives Hermite-Gaussian modes.
# The p + 1 modes of order p span the same space as the Hermite-Gaussian modes of order p, for any ellipticity.
# ---------------------------------------------------------------------------------------------------------------

def inceGaussianModes(maxOrder: int) -> list[tuple[str, int, int]]:
    """
    All Ince-Gaussian mode indices up to maxOrder, as (parity, p, m) with parity 'e' (even) or 'o' (odd)
    """
    modes = []
    for p in range(maxOrder + 1):
        modes += [("e", p, m) for m in range(p % 2, p + 1, 2)]
        modes += [("o", p, m) for m in range(2 - p % 2, p + 1, 2)]
    return modes


def incePolynomial(parity: str, p: int, m: int, ellipticity: float) -> tuple[np.ndarray, np.ndarray]:
    """
    Fourier series of the Ince polynomial C_p^m (parity 'e') or S_p^m (parity 'o'):
        C_p^m(eta) = sum_j A_j cos(k_j eta),    S_p^m(eta) = sum_j A_j sin(k_j eta)

    Solves the Ince equation y'' + ellipticity sin(2 eta) y' + (a - p ellipticity cos(2 eta)) y = 0 as an eigenvalue
    problem on the coefficients; the series terminates exactly at k = p. Eigenvalues sorted ascending map to m.

    Returns:
        (np.ndarray, np.ndarray): wavenumbers k (int), coefficients A (float), with A at k = m positive
    """
    if parity == "e":
        k = np.arange(p % 2, p + 1, 2)
    elif parity == "o":
        k = np.arange(2 - p % 2, p + 1, 2)
    else:
        raise ValueError("parity must be 'e' or 'o'")
    if m not in k:
        raise ValueError(f"Invalid Ince mode ({parity}, {p}, {m})")

    # Substituting the series in the Ince equation, A_k cos(k eta) contributes
    #   (eps/2)(k - p) A_k to cos((k + 2) eta)  and  -(eps/2)(k + p) A_k to cos((k - 2) eta)  (same for sin),
    # with cos(-x) = cos(x), sin(-x) = -sin(x), sin(0) = 0.
    index = {int(kj): j for j, kj in enumerate(k)}
    T = np.zeros((k.size, k.size))
    half = 0.5 * ellipticity
    for col, kj in enumerate(k):
        kj = int(kj)
        if kj + 2 in index:
            T[index[kj + 2], col] += half * (kj - p)
        kd = kj - 2
        if abs(kd) not in index:
            continue
        if kd < 0 and parity == "o":
            T[index[-kd], col] += half * (kj + p)
        else:
            T[index[abs(kd)], col] += -half * (kj + p)

    a, vectors = np.linalg.eig(np.diag(k.astype(float) ** 2) - T)
    order = np.argsort(a.real)
    A = vectors[:, order[index[m]]].real
    A /= np.sign(A[index[m]]) * np.linalg.norm(A)
    return k, A


class _EllipticGrid:
    """
    Elliptic coordinates and Gaussian envelope on a grid, shared by all the modes of one basis
    """
    def __init__(self, X, Y, w, ellipticity):
        f = w * np.sqrt(0.5 * ellipticity)
        q = np.arccosh((X + 1j * Y) / f)  # f cosh(xi + i eta) = x + i y, xi >= 0
        self.xi = q.real
        self.eta = q.imag
        self.envelope = np.exp(-(np.square(X) + np.square(Y)) / w ** 2)
        self.ellipticity = ellipticity

    def mode(self, parity, p, m):
        """
        Real Ince-Gaussian profile, normalized so that sum(u²) = 1 on the grid
        """
        k, A = incePolynomial(parity, p, m, self.ellipticity)
        if parity == "e":
            radial = sum(Aj * np.cosh(kj * self.xi) for kj, Aj in zip(k, A))
            angular = sum(Aj * np.cos(kj * self.eta) for kj, Aj in zip(k, A))
        else:
            radial = sum(Aj * np.sinh(kj * self.xi) for kj, Aj in zip(k, A))
            angular = sum(Aj * np.sin(kj * self.eta) for kj, Aj in zip(k, A))
        u = radial * angular * self.envelope
        return u / np.sqrt(np.sum(np.square(u)))


@dataclass
class InceGaussianFit:
    """
    Ince-Gaussian modal decomposition of a ZBF, see ZBF.fitInceGaussian.

    Coefficients are at the ZBF plane (Gouy phase included) and in sqrt(W): |c|² is the power in the mode.
    """
    ellipticity: float
    waist: float  # beam radius w in mm at the plane of the fitted fundamental Gaussian, shared by x and y
    radiusOfCurvature: float  # wavefront radius of curvature R in mm of the fitted fundamental Gaussian, inf if flat
    modes: list[tuple[str, int, int]]  # (parity, p, m)
    xCoefficients: np.ndarray  # complex, one per mode
    yCoefficients: np.ndarray | None  # None if the ZBF is not polarized in y
    Ex: np.ndarray  # reconstructed E-field in x, same phase reference as ZBF.Ex
    Ey: np.ndarray | None  # reconstructed E-field in y, same phase reference as ZBF.Ey
    totalPower: float  # total power of the ZBF in Watts

    @property
    def coefficients(self) -> tuple[np.ndarray | None, np.ndarray]:
        """
        (yCoefficients, xCoefficients)
        """
        return self.yCoefficients, self.xCoefficients

    @property
    def modePower(self) -> np.ndarray:
        """
        Power in Watts in each mode, x and y components summed
        """
        power = np.square(np.abs(self.xCoefficients))
        if self.yCoefficients is not None:
            power = power + np.square(np.abs(self.yCoefficients))
        return power

    @property
    def powerFraction(self) -> float:
        """
        Fraction of the ZBF total power captured by the modes
        """
        return float(np.sum(self.modePower) / self.totalPower)

    @property
    def concentration(self) -> float:
        """
        sum(P²) / sum(P)² over the mode powers: 1 for a single mode, 1/N for N equal modes
        """
        return _concentration(self.modePower)

    def __str__(self):
        lines = [f"Ince-Gaussian fit: ellipticity = {self.ellipticity:.4g}, w = {self.waist:.6g} mm, "
                 f"R = {self.radiusOfCurvature:.6g} mm, "
                 f"{len(self.modes)} modes, power captured = {100.0 * self.powerFraction:.2f} %, "
                 f"concentration = {self.concentration:.3f}"]
        for j in np.argsort(self.modePower)[::-1][:10]:
            parity, p, m = self.modes[j]
            lines.append(f"  IG^{parity}_{p},{m}: {100.0 * self.modePower[j] / self.totalPower:6.2f} %")
        return "\n".join(lines)


def _hermiteGaussRows(s, maxOrder):
    """
    Normalized Hermite functions phi_n(s) = H_n(s) exp(-s²/2) / sqrt(2^n n! sqrt(pi)), n = 0..maxOrder,
    by stable recurrence, then normalized on the grid
    """
    rows = np.empty((maxOrder + 1, s.size))
    rows[0] = np.exp(-0.5 * np.square(s))
    if maxOrder > 0:
        rows[1] = np.sqrt(2.0) * s * rows[0]
    for n in range(1, maxOrder):
        rows[n + 1] = np.sqrt(2.0 / (n + 1)) * s * rows[n] - np.sqrt(n / (n + 1)) * rows[n - 1]
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def _concentration(modePower):
    total = np.sum(modePower)
    return float(np.sum(np.square(modePower)) / total ** 2) if total > 0.0 else 0.0


class ZBF:
    def __init__(self, filename: Path | str):
        self._filename = Path(filename).expanduser().resolve()
        (version, nx, ny, isPolarized, units, dx, dy, zposition_x, rayleigh_x, waist_x, zposition_y, rayleigh_y, waist_y,
         wavelength, index, receiverEfficiency, systemEfficiency, Ex, Ey) = self.readBeamFile()
        self._version: int = version
        self._nx: int = nx
        self._ny: int = ny
        self._units: int = units
        self._dx: float = dx
        self._dy: float = dy
        self._zposition_x: float = zposition_x
        self._rayleigh_x: float = rayleigh_x
        self._waist_x: float = waist_x
        self._zposition_y: float = zposition_y
        self._rayleigh_y: float = rayleigh_y
        self._waist_y: float = waist_y
        self._wavelength: float = wavelength  # in beam units in the current medium
        self._index: float = index
        self._theta_x = 0.0
        if self._rayleigh_x > 0.0:
            self._theta_x: float = np.arctan(self._waist_x / self._rayleigh_x)
        self._theta_y = 0.0
        if self._rayleigh_y > 0.0:
            self._theta_y: float = np.arctan(self._waist_y / self._rayleigh_y)
        self._receiverEfficiency: float = receiverEfficiency
        self._systemEfficiency: float = systemEfficiency
        self._Ex: np.ndarray = Ex  # complex128, shape (ny, nx)
        self._Ey: np.ndarray | None = Ey  # complex128, shape (ny, nx), None if never polarized

    @property
    def name(self) -> str:
        """
        Returns:
            (float): Filename
        """
        return self._filename.name

    @property
    def beamUnitsToMillimeters(self):
        """
        Returns:
            (float): Conversion factor from beam units to mm
        """
        if self._units == 0:  # mm
            return 1.0
        elif self._units == 1:  # cm
            return 10.0
        elif self._units == 2:  # inch
            return 25.4
        elif self._units == 3:  # m
            return 1000.0
        raise ValueError(f"Units {self._units} not supported")

    # Per-axis conventions:
    #   xVar, yVar, zVar        scalar per axis
    #   var   = (yVar, xVar)          numpy axis order, as shape = (ny, nx)
    #   var3  = (zVar, yVar, xVar)    numpy axis order, as shape3 = (nz, ny, nx)
    # A ZBF is a single transverse plane: z members are constants.

    @property
    def xIsPolarized(self) -> bool:
        """
        Has E-field in the x direction? Always True for a ZBF.
        """
        return True

    @property
    def yIsPolarized(self) -> bool:
        """
        Has E-field in the y direction?
        """
        return self._Ey is not None

    @property
    def zIsPolarized(self) -> bool:
        """
        Has E-field in the z direction? Always False for a ZBF (TEM approximation, see module docstring).
        """
        return False

    @property
    def isPolarized(self) -> tuple[bool, bool]:
        """
        (yIsPolarized, xIsPolarized)
        """
        return self.yIsPolarized, self.xIsPolarized

    @property
    def isPolarized3(self) -> tuple[bool, bool, bool]:
        """
        (zIsPolarized, yIsPolarized, xIsPolarized)
        """
        return self.zIsPolarized, self.yIsPolarized, self.xIsPolarized

    @property
    def refractiveIndex(self) -> float:
        """
        Returns:
            (float): Index of refraction in the current medium
        """
        return self._index

    @property
    def wavelength(self) -> float:
        """
        Returns:
            (float): Wavelength in µm in the current medium
        """
        return self._wavelength * self.beamUnitsToMillimeters * 1000.0

    @property
    def xSampleSize(self) -> int:
        """
        Number of sampling points in the x direction (nx)
        """
        return self._nx

    @property
    def ySampleSize(self) -> int:
        """
        Number of sampling points in the y direction (ny)
        """
        return self._ny

    @property
    def zSampleSize(self) -> int:
        """
        Number of sampling points in the z direction. Always 1 for a ZBF (single plane).
        """
        return 1

    @property
    def shape(self) -> tuple[int, int]:
        """
        (ny, nx), the shape of Ex and Ey
        """
        return self.ySampleSize, self.xSampleSize

    @property
    def shape3(self) -> tuple[int, int, int]:
        """
        (nz, ny, nx)
        """
        return self.zSampleSize, self.ySampleSize, self.xSampleSize

    @property
    def xSpacing(self) -> float:
        """
        Distance in mm between sampling points in the x direction (dx)
        """
        return self._dx * self.beamUnitsToMillimeters

    @property
    def ySpacing(self) -> float:
        """
        Distance in mm between sampling points in the y direction (dy)
        """
        return self._dy * self.beamUnitsToMillimeters

    @property
    def zSpacing(self) -> float:
        """
        Distance in mm between sampling points in the z direction. Always 0 for a ZBF (single plane).
        """
        return 0.0

    @property
    def spacing(self) -> tuple[float, float]:
        """
        (dy, dx) in mm, e.g. np.gradient(zbf.Ex, *zbf.spacing)
        """
        return self.ySpacing, self.xSpacing

    @property
    def spacing3(self) -> tuple[float, float, float]:
        """
        (dz, dy, dx) in mm
        """
        return self.zSpacing, self.ySpacing, self.xSpacing

    @property
    def x(self) -> np.ndarray[tuple[int], np.dtype[np.float64]]:
        """
        Sample points positions in mm in the x direction
        """
        return (np.arange(self._nx) - self._nx // 2) * self.xSpacing

    @property
    def y(self) -> np.ndarray[tuple[int], np.dtype[np.float64]]:
        """
        Sample points positions in mm in the y direction
        """
        return (np.arange(self._ny) - self._ny // 2) * self.ySpacing

    @property
    def z(self) -> np.ndarray[tuple[int], np.dtype[np.float64]]:
        """
        Sample points positions in mm in the z direction. Always [0.0] for a ZBF (the plane itself).
        """
        return np.zeros(self.zSampleSize)

    @property
    def coordinates(self) -> tuple[np.ndarray, np.ndarray]:
        """
        (y, x) sample points positions in mm, e.g. np.meshgrid(*zbf.coordinates, indexing="ij")
        """
        return self.y, self.x

    @property
    def coordinates3(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        (z, y, x) sample points positions in mm
        """
        return self.z, self.y, self.x

    @property
    def xWidth(self) -> float:
        """
        Window width in mm in the x direction
        """
        return (self._nx - 1) * self.xSpacing

    @property
    def yWidth(self) -> float:
        """
        Window width in mm in the y direction
        """
        return (self._ny - 1) * self.ySpacing

    @property
    def zWidth(self) -> float:
        """
        Window width in mm in the z direction. Always 0 for a ZBF (single plane).
        """
        return 0.0

    @property
    def width(self) -> tuple[float, float]:
        """
        (yWidth, xWidth) in mm
        """
        return self.yWidth, self.xWidth

    @property
    def width3(self) -> tuple[float, float, float]:
        """
        (zWidth, yWidth, xWidth) in mm
        """
        return self.zWidth, self.yWidth, self.xWidth

    @property
    def Ex(self) -> np.ndarray[tuple[int, int], np.dtype[np.complex128]]:
        """
        Complex E-field in x (a copy)
        """
        return self._Ex.copy()

    @property
    def Ey(self) -> np.ndarray[tuple[int, int], np.dtype[np.complex128]]:
        """
        Complex E-field in y (a copy, zeros if not polarized)
        """
        if self._Ey is None:
            return np.zeros(self.shape, dtype=np.complex128)
        return self._Ey.copy()

    @property
    def Ez(self) -> np.ndarray[tuple[int, int], np.dtype[np.complex128]]:
        """
        Complex E-field in z (zero: TEM approximation, see module docstring)
        """
        return np.zeros(self.shape, dtype=np.complex128)

    @property
    def E(self) -> list[np.ndarray[tuple[int, int], np.dtype[np.complex128]]]:
        """
        Complex E-field components [Ex, Ey, Ez]
        """
        return [self.Ex, self.Ey, self.Ez]

    @property
    def _intensity(self) -> np.ndarray:
        """
        |Ex|² + |Ey|² per sample, in Watts
        """
        I = np.square(np.abs(self._Ex))
        if self._Ey is not None:
            I += np.square(np.abs(self._Ey))
        return I

    @property
    def _pixelArea_mm2(self) -> float:
        return self._dx * self._dy * self.beamUnitsToMillimeters ** 2

    def _rescaleField(self, oldValue, newValue, name):
        """
        Scales the E-field so a quantity proportional to |E|² goes from oldValue to newValue.
        """
        if newValue < 0.0:
            raise ValueError(f"{name} must be >= 0, got {newValue}")
        if oldValue == 0.0:
            if newValue == 0.0:
                return
            raise ValueError(f"Cannot set {name} to {newValue}: the E-field is zero")
        self._scaleField(np.sqrt(newValue / oldValue))

    def _scaleField(self, scalingFactor):
        self._Ex *= scalingFactor
        if self._Ey is not None:
            self._Ey *= scalingFactor

    @property
    def totalPower(self) -> float:
        """
        Total power in Watts

        Note:
            The Ex and Ey values are defined such that the Ex*Ex + Ey*Ey is in units of watts.
            Ref: https://ansyshelp.ansys.com/public/account/secured?returnURL=%2Fpublic%2FViews%2FSecured%2FZemax%2Fv251%2Fen%2FOpticStudio_User_Guide%2FOpticStudio_Help%2Ftopics%2FZemax_Beam_File_ZBF_Binary_Format.html

            E_ZBF = E_rms * sqrt(dx * dy * n_medium / Z_0)
            Where
            n_medium: Refractive index of the medium
            Z_0: Impedance of free space =  376.73031341259 Ohms
        """
        return np.sum(self._intensity)

    def setTotalPower(self, newTotalPower):
        """
        Sets total power in Watts

        Args:
            newTotalPower (float): Total power in Watts, >= 0

        Raises:
            ValueError: newTotalPower < 0, or newTotalPower > 0 for a zero E-field
        """
        self._rescaleField(self.totalPower, newTotalPower, "total power")

    @property
    def irradiance(self):
        """
        Irradiance, the Poynting vector norm, in Watts/mm²
        """
        return self._intensity / self._pixelArea_mm2

    # Poynting vector S = Re(E x H*) with rms fields, in Watts/mm².
    # Zemax POP (TEM approximation, see module docstring): H = (n / Z_0) z x E and Ez = 0,
    # so S is along z and its norm is the irradiance; the transverse components are zero.

    @property
    def xPoynting(self) -> np.ndarray[tuple[int, int], np.dtype[np.float64]]:
        """
        Poynting vector in the x direction in Watts/mm². Always zero for a ZBF (TEM approximation).
        """
        return np.zeros(self.shape)

    @property
    def yPoynting(self) -> np.ndarray[tuple[int, int], np.dtype[np.float64]]:
        """
        Poynting vector in the y direction in Watts/mm². Always zero for a ZBF (TEM approximation).
        """
        return np.zeros(self.shape)

    @property
    def zPoynting(self) -> np.ndarray[tuple[int, int], np.dtype[np.float64]]:
        """
        Poynting vector in the z direction (propagation, z+) in Watts/mm². Equals the irradiance for a ZBF.
        """
        return self.irradiance

    @property
    def poynting(self) -> tuple[np.ndarray, np.ndarray]:
        """
        (yPoynting, xPoynting) in Watts/mm²
        """
        return self.yPoynting, self.xPoynting

    @property
    def poynting3(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        (zPoynting, yPoynting, xPoynting) in Watts/mm²
        """
        return self.zPoynting, self.yPoynting, self.xPoynting

    @property
    def peakIrradiance(self) -> float:
        """
        Max value in the irradiance in Watts/mm²
        """
        return np.max(self.irradiance)

    def setPeakIrradiance(self, newPeakIrradiance):
        """
        Sets peak irradiance in Watts/mm²

        Args:
            newPeakIrradiance (float): Max value in the irradiance in Watts/mm², >= 0

        Raises:
            ValueError: newPeakIrradiance < 0, or newPeakIrradiance > 0 for a zero E-field
        """
        self._rescaleField(self.peakIrradiance, newPeakIrradiance, "peak irradiance")

    @property
    def phase(self):
        """
        Phase of the E-field.

        Note:
             For mixed polarization field, the phase is the intensity-weighted phasor average
        """
        # Intensity-weighted phasor average: |E|² exp(j arg E) = |E| E
        # Reduces to arg(Ex) when Ey = 0
        phasor = np.abs(self._Ex) * self._Ex
        if self._Ey is not None:
            phasor += np.abs(self._Ey) * self._Ey
        return np.angle(phasor)

    @staticmethod
    def _getIrradianceMask(irr, cutoff):
        irrMask = irr > cutoff * np.max(irr)
        return np.logical_or(irrMask, scipy.ndimage.binary_fill_holes(irrMask))

    def display(self, title=None, polarization="xy"):
        """
        Displays irradiance and phase

        Args:
            title (str | None, optional): Title of the figure. If None, the title is the name of the file. default=None
            polarization (str, optional): {'x', 'y', 'xy'} Field Polarization to display. If zbf.yIsPolarized=False, this argument is ignored and the 'x' option is displayed. default='xy'

        Note:
            Needs matplotlib: pip install "zbf[plot]"
        """
        import matplotlib.pyplot as plt

        # Get axes
        x = self.x
        y = self.y

        # Get values
        polarization = polarization.casefold()
        title_suffix = ""
        if not self.yIsPolarized or polarization == "x":
            irr = np.square(np.abs(self._Ex)) / self._pixelArea_mm2
            phi = np.angle(self._Ex)
            title_suffix = " - X Polarization"
        elif polarization == "y":
            irr = np.square(np.abs(self._Ey)) / self._pixelArea_mm2
            phi = np.angle(self._Ey)
            title_suffix = " - Y Polarization"
        elif polarization == "xy":
            irr = self.irradiance
            phi = self.phase
            title_suffix = " - Mixed polarization"
        else:
            raise ValueError("polarization must be 'x', 'y' or 'xy'")
        irrMask = self._getIrradianceMask(irr, 0.0001)
        phi *= irrMask

        # Plot results
        fig, (ax1, ax2) = plt.subplots(1, 2, sharex=True, sharey=True, figsize=(16, 8))
        if title is None:
            title = self._filename.name + title_suffix

        fig.suptitle(title, fontsize=14)

        pcm_irr = ax1.pcolormesh(x, y, irr, cmap="magma", shading="auto")
        fig.colorbar(pcm_irr, ax=ax1, label="Irradiance (W/mm²)")
        ax1.set_xlabel("X - Position (in mm)")
        ax1.set_ylabel("Y - Position (in mm)")
        ax1.set_aspect('equal')
        ax1.set_adjustable('box')

        pcm_phase = ax2.pcolormesh(x, y, phi, cmap="twilight", vmin=-np.pi, vmax=np.pi)
        fig.colorbar(pcm_phase, ax=ax2, label="Phase (radians)")
        ax2.set_aspect('equal')
        ax2.set_adjustable('box')
        ax2.set_xlabel("X - Position (in mm)")
        ax2.set_ylabel("Y - Position (in mm)")

        plt.tight_layout()
        plt.show()

    def _sphericalPhaseShift(self, sign):
        """
        If |z| > zR, multiplies by exp(sign j k r² / (2 R(z)) to change the phase reference:
        sign=+1 from flat (cartesian) plane to spherical surface, sign=-1 from spherical surface to flat plane.

        Note:
            To get a smoother phase profile, Zemax references the phase to a sphere instead of a flat plane when outside the rayleigh range.
        """
        k = 2.0 * np.pi / self._wavelength
        x = (np.arange(self._nx) - self._nx // 2) * self._dx
        y = (np.arange(self._ny) - self._ny // 2) * self._dy
        X, Y = np.meshgrid(x, y)

        phaseShift = 1.0
        if self._rayleigh_x > 0.0 and np.abs(self._zposition_x) > self._rayleigh_x:
            invRz_x = self._zposition_x / (self._zposition_x ** 2 + self._rayleigh_x ** 2)
            phaseShift *= np.exp(sign * 1j * 0.5 * k * invRz_x * np.square(X))

        if self._rayleigh_y > 0.0 and np.abs(self._zposition_y) > self._rayleigh_y:
            invRz_y = self._zposition_y / (self._zposition_y ** 2 + self._rayleigh_y ** 2)
            phaseShift *= np.exp(sign * 1j * 0.5 * k * invRz_y * np.square(Y))

        self._scaleField(phaseShift)

    @property
    def xHalfAngle(self) -> float:
        """
        Far-field half-angle of divergence in radians in the x direction
        """
        return self._theta_x

    @property
    def yHalfAngle(self) -> float:
        """
        Far-field half-angle of divergence in radians in the y direction
        """
        return self._theta_y

    @property
    def halfAngle(self) -> tuple[float, float]:
        """
        (yHalfAngle, xHalfAngle) in radians
        """
        return self.yHalfAngle, self.xHalfAngle

    def _calculateFarfieldHalfAngle(self) -> tuple[float, float]:
        """
        Calculates far-field D4sigma half-angles of divergence (in radians).

        Note:
            This method expects the phase to be referenced to a flat (cartesian) plane.
            It only computes: setPilotBeam is the only method that stores the pilot beam.

        Returns:
            (float, float): theta_x in radians, theta_y in radians
        """
        # Step 1: 2D FFT to get far-field irradiance
        Ex_ff = np.fft.fftshift(np.fft.fft2(np.fft.ifftshift(self._Ex), s=(self._ny, self._nx)))
        I_ff = np.abs(Ex_ff) ** 2
        if self.yIsPolarized:
            Ey_ff = np.fft.fftshift(np.fft.fft2(np.fft.ifftshift(self._Ey), s=(self._ny, self._nx)))
            I_ff += np.abs(Ey_ff) ** 2
        I_ff_max = np.max(I_ff)
        if I_ff_max <= 0.0:  # Handle zero power case
            return 0.0, 0.0
        I_ff /= I_ff_max  # normalization for numerical accuracy

        # Convert spatial frequencies to angles (radians)
        fx = np.fft.fftshift(np.fft.fftfreq(self._nx, d=self._dx))
        fy = np.fft.fftshift(np.fft.fftfreq(self._ny, d=self._dy))

        # Filter out evanescent waves
        # wavelength, dx and dy must have the same units
        valid_x = np.abs(self._wavelength * fx) < 1.0
        valid_y = np.abs(self._wavelength * fy) < 1.0

        theta_x = np.arcsin(self._wavelength * fx[valid_x])
        theta_y = np.arcsin(self._wavelength * fy[valid_y])
        I_ff = I_ff[np.ix_(valid_y, valid_x)]

        # Step 2: D4sigma second-moment calculation
        # ref: https://en.wikipedia.org/wiki/Beam_diameter#D4%CF%83_or_second-moment_width
        Ix = np.trapezoid(I_ff, theta_y, axis=0)
        Iy = np.trapezoid(I_ff, theta_x, axis=1)
        intIx = np.trapezoid(Ix, theta_x)
        intIy = np.trapezoid(Iy, theta_y)
        if intIx <= 0 or intIy <= 0:  # Handle zero power case
            return 0.0, 0.0

        centroid_x = np.trapezoid(theta_x * Ix, theta_x) / intIx
        centroid_y = np.trapezoid(theta_y * Iy, theta_y) / intIy

        var_x = max(0.0, np.trapezoid(np.square(theta_x - centroid_x) * Ix, theta_x) / intIx)
        var_y = max(0.0, np.trapezoid(np.square(theta_y - centroid_y) * Iy, theta_y) / intIy)

        # 2σ = 1/e² for a gaussian
        return float(2.0 * np.sqrt(var_x)), float(2.0 * np.sqrt(var_y))

    @property
    def xDistanceFromWaist(self) -> float:
        """
        Distance in mm from the pilot beam waist in the x direction
        """
        return self._zposition_x * self.beamUnitsToMillimeters

    @property
    def yDistanceFromWaist(self) -> float:
        """
        Distance in mm from the pilot beam waist in the y direction
        """
        return self._zposition_y * self.beamUnitsToMillimeters

    @property
    def distanceFromWaist(self) -> tuple[float, float]:
        """
        (yDistanceFromWaist, xDistanceFromWaist) in mm
        """
        return self.yDistanceFromWaist, self.xDistanceFromWaist

    @property
    def xWaist(self) -> float:
        """
        Pilot beam waist in mm in the x direction
        """
        return self._waist_x * self.beamUnitsToMillimeters

    @property
    def yWaist(self) -> float:
        """
        Pilot beam waist in mm in the y direction
        """
        return self._waist_y * self.beamUnitsToMillimeters

    @property
    def waist(self) -> tuple[float, float]:
        """
        (yWaist, xWaist) in mm
        """
        return self.yWaist, self.xWaist

    @property
    def xRayleigh(self) -> float:
        """
        Pilot beam Rayleigh range in mm in the x direction
        """
        return self._rayleigh_x * self.beamUnitsToMillimeters

    @property
    def yRayleigh(self) -> float:
        """
        Pilot beam Rayleigh range in mm in the y direction
        """
        return self._rayleigh_y * self.beamUnitsToMillimeters

    @property
    def rayleigh(self) -> tuple[float, float]:
        """
        (yRayleigh, xRayleigh) in mm
        """
        return self.yRayleigh, self.xRayleigh

    def setPilotBeam(self, zposition_mm, reverse=False):
        """
        Sets the pilot beam (gaussian beam fit) parameters using far field calculation.
        This is the only method that modifies the pilot beam after loading.

        Note:
            Automatically sets the correct phase reference (spherical or flat plane) for Zemax.

        Args:
            zposition_mm (float | None): z position relative to the pilot beam waist in mm, after reversal if reverse=True.
                If None, the z position is not updated (only its sign is flipped if reverse=True).
            reverse (bool, optional): reverse the propagation direction: conjugates the E-field (on the flat phase
                reference) and flips the sign of the z position. default=False
        """
        if not self._wavelength:
            raise ValueError("Undefined wavelength")

        self._sphericalPhaseShift(-1)

        if reverse:
            self._Ex = self._Ex.conj()
            if self._Ey is not None:
                self._Ey = self._Ey.conj()
            self._zposition_x = -self._zposition_x
            self._zposition_y = -self._zposition_y

        self._theta_x, self._theta_y = self._calculateFarfieldHalfAngle()  # needs phase referenced on flat plane

        if zposition_mm is not None:
            z = zposition_mm / self.beamUnitsToMillimeters
            self._zposition_x = float(z)
            self._zposition_y = float(z)

        if self._theta_x > 0.0:
            self._waist_x = float(self._wavelength / (np.pi * np.tan(self._theta_x)))  # in lens units
            self._rayleigh_x = float(self._waist_x / np.tan(self._theta_x))
        else:
            self._waist_x = 0.0
            self._rayleigh_x = 0.0

        if self._theta_y > 0.0:
            self._waist_y = float(self._wavelength / (np.pi * np.tan(self._theta_y)))  # in lens units
            self._rayleigh_y = float(self._waist_y / np.tan(self._theta_y))
        else:
            self._waist_y = 0.0
            self._rayleigh_y = 0.0

        self._sphericalPhaseShift(+1)

    def resampleWindow(self, newSampleSize, reload=False):
        """
        Sets optimal xWidth and yWidth for Zemax's Physical Optics Propagation algorithm.

        Note:
            Extrapolates using the pilot beam. So the pilot beam needs to be set.
            Never sets the pilot beam: with reload=True, the pilot beam is the one of the file.

        Args:
            newSampleSize (int): power of 2, min=32, max=8192
            reload (bool, optional): reload from binary file before resampling? The total power is kept,
                the pilot beam is the file's. default=False

        Raises:
            ValueError: undefined wavelength or pilot beam (in the file, if reload=True), invalid newSampleSize.
                The object is left unchanged.
        """
        newSampleSize = int(newSampleSize)
        if newSampleSize < 32 or newSampleSize > 8192 or newSampleSize.bit_count() != 1:
            raise ValueError("newSampleSize must be a power of 2, min 32 max 8192")

        # Reload original file to allow multiple up and down resampling without loss of information.
        # Checked on a fresh object first, so that a failing reload leaves self unchanged.
        if reload:
            original = type(self)(self._filename)
            if not original._wavelength:
                raise ValueError(f"Undefined wavelength in {original._filename}")
            if not (original._rayleigh_x > 0.0 and original._rayleigh_y > 0.0):
                raise ValueError(f"Undefined pilot beam in {original._filename}: cannot reload it for resampling. "
                                 f"Call setPilotBeam and writeBeamFile, or resample without reload.")
            totalPower = self.totalPower
            self.__dict__.update(original.__dict__)
            self.setTotalPower(totalPower)
        elif not self._wavelength:
            raise ValueError("Undefined wavelength")
        elif not (self._rayleigh_x > 0.0 and self._rayleigh_y > 0.0):
            raise ValueError("Undefined pilot beam: call setPilotBeam first")

        # Save copy of old grid
        dx1 = self._dx
        dy1 = self._dy
        x1 = (np.arange(self._nx) - self._nx // 2) * self._dx
        y1 = (np.arange(self._ny) - self._ny // 2) * self._dy

        # Construct new optimal grid
        self._nx = newSampleSize
        self._ny = newSampleSize
        widthX = self._waist_x * np.sqrt(1.0 + (self._zposition_x / self._rayleigh_x) ** 2) * np.sqrt(self._nx)
        widthY = self._waist_y * np.sqrt(1.0 + (self._zposition_y / self._rayleigh_y) ** 2) * np.sqrt(self._ny)
        # Ref: https://ansyshelp.ansys.com/account/secured?returnURL=%2FViews%2FSecured%2FZemax%2Fv261%2Fen%2FOpticStudio_User_Guide%2FOpticStudio_Help%2Ftopics%2FComments_about_Point_Spacing_and_Sampling.html
        # Note: This implementation omits the sqrt(pi) coefficient so the result is more zoomed in by factor ~1.77
        self._dx = widthX / (self._nx - 1)
        self._dy = widthY / (self._ny - 1)
        x = (np.arange(self._nx) - self._nx // 2) * self._dx
        y = (np.arange(self._ny) - self._ny // 2) * self._dy
        X, Y = np.meshgrid(x, y)

        # Interpolate E-field
        def interpolate2d(x1, y1, data1, x2, y2):
            interp = scipy.interpolate.RegularGridInterpolator(
                (y1, x1), np.asarray(data1), fill_value=0.0, bounds_error=False)
            X2, Y2 = np.meshgrid(x2, y2)
            return interp((Y2, X2))
        
        rescaleFactor = np.sqrt(self._dx * self._dy / (dx1 * dy1))  # E_ZBF = E_rms sqrt(dx * dy * n_medium / Z_0)
        self._Ex = interpolate2d(x1, y1, self._Ex, x, y) * rescaleFactor
        if self._Ey is not None:
            self._Ey = interpolate2d(x1, y1, self._Ey, x, y) * rescaleFactor

        # Calculate gaussian beam approximation
        # Note: We ignore the constant phase term (Gouy phase + jkz) and instead match that of the real beam in (0,0)
        k = 2.0 * np.pi / self._wavelength
        def gaussian(z, w0, zR, r2):
            wz = w0 * np.sqrt(1.0 + (z / zR) ** 2)
            quadraticPhase = 1.0  # Zemax phase reference to a sphere outside rayleig range
            if np.abs(z) <= zR:
                invRz = z / (z ** 2 + zR ** 2)
                quadraticPhase = np.exp(-1j * 0.5 * k * invRz * r2)
            return np.exp(-r2 / wz ** 2) * quadraticPhase  # amplitude 1 at r = 0: blend() scales it to the peak

        gx = gaussian(self._zposition_x, self._waist_x, self._rayleigh_x, np.square(X))
        gy = gaussian(self._zposition_y, self._waist_y, self._rayleigh_y, np.square(Y))
        g = gx * gy

        # Blend interpolated E-field with gaussian beam approximation using irradiance mask
        cutoff = np.exp(-2.0)
        blendPower = 10.0  # higher blend power corresponds to shaper cutoff

        def blend(E):
            I = np.square(np.abs(E))
            if not np.any(I):
                return E
            I0 = np.max(I)
            phi0 = np.angle(E[self._ny // 2, self._nx // 2])
            gE = np.sqrt(I0) * g * np.exp(1j * phi0)
            irrMask = np.logical_not(self._getIrradianceMask(I, cutoff))
            alpha = irrMask * (1.0 - I / (I0 * cutoff)) ** blendPower
            return (1.0 - alpha) * E + alpha * gE

        self._Ex = blend(self._Ex)
        if self._Ey is not None:
            self._Ey = blend(self._Ey)

    def reversePropagationDirection(self):
        """
        Takes the complex conjugate of the E-field and flips the sign of the zposition of the pilot beam.

        Note:
            Goes through setPilotBeam, so the waist and Rayleigh range are refitted from the far field.
        """
        self.setPilotBeam(None, reverse=True)

    def fitInceGaussian(self, maxOrder=6, ellipticity=None) -> InceGaussianFit:
        """
        Decomposes the E-field on Ince-Gaussian modes up to maxOrder, Ex and Ey separately on the same basis.

        Note:
            The basis is built on a fundamental Gaussian (beam radius w and wavefront curvature R at the plane,
            shared by x and y) fitted to maximize the power captured up to maxOrder, starting from the pilot beam
            (w = sqrt(wx wy), mean curvature). Modes are centered on the grid, with their foci on the x axis.
            The pilot beam must be set (from the file or setPilotBeam).

        Args:
            maxOrder (int, optional): highest mode order p. default=6
            ellipticity (float | None, optional): ellipticity of the basis. If None, it is searched in [1e-2, 1e2]
                to maximize the concentration of power in the fewest modes (the total captured power does not
                depend on the ellipticity). default=None

        Returns:
            (InceGaussianFit): coefficients, reconstructed field and captured power
        """
        if not self._wavelength:
            raise ValueError("Undefined wavelength")
        if not (self._rayleigh_x > 0.0 and self._rayleigh_y > 0.0):
            raise ValueError("Undefined pilot beam: call setPilotBeam first")
        totalPower = self.totalPower
        if totalPower == 0.0:
            raise ValueError("Cannot fit a zero E-field")

        x, y = self.x, self.y  # mm
        Y, X = np.meshgrid(y, x, indexing="ij")
        R2 = np.square(X) + np.square(Y)
        k = 2.0 * np.pi / (self.wavelength * 1e-3)  # 1/mm in the medium

        # Back to the flat phase reference: outside the Rayleigh range Zemax references the phase to the pilot
        # sphere (see _sphericalPhaseShift). Inside, the flat-frame field carries exp(-j k r² / (2 R(z))).
        toFlat = np.ones(self.shape, dtype=np.complex128)
        invR0, w0z = [], []
        for z, zR, w0, A2 in ((self.xDistanceFromWaist, self.xRayleigh, self.xWaist, np.square(X)),
                              (self.yDistanceFromWaist, self.yRayleigh, self.yWaist, np.square(Y))):
            invR = z / (z ** 2 + zR ** 2)
            if np.abs(z) > zR:
                toFlat = toFlat * np.exp(-1j * 0.5 * k * invR * A2)
            invR0.append(invR)
            w0z.append(w0 * np.sqrt(1.0 + (z / zR) ** 2))
        flat = [self._Ex * toFlat] + ([self._Ey * toFlat] if self.yIsPolarized else [])

        def uncurve(invR):
            return np.exp(1j * 0.5 * k * invR * R2)

        # Fundamental Gaussian of the basis: w and R maximize the power captured up to maxOrder. The captured power
        # does not depend on the ellipticity, so it is computed on the separable Hermite-Gaussian basis.
        # Start: pilot beam, w = sqrt(wx wy) and mean curvature. For a multimode beam the pilot beam from
        # setPilotBeam (D4sigma) is wider in angle than the fundamental Gaussian, hence the fit.
        orders = np.add.outer(np.arange(maxOrder + 1), np.arange(maxOrder + 1)) <= maxOrder

        def captured(w, invR):
            Hx = _hermiteGaussRows(np.sqrt(2.0) * x / w, maxOrder)
            Hy = _hermiteGaussRows(np.sqrt(2.0) * y / w, maxOrder)
            curve = uncurve(invR)
            return sum(np.sum(np.square(np.abs(Hy @ (F * curve) @ Hx.T))[orders]) for F in flat)

        wStart = float(np.sqrt(w0z[0] * w0z[1]))
        phaseScale = 0.5 * k * wStart ** 2  # curvature as the phase at r = wStart, for a well-scaled search
        start = np.array([0.0, phaseScale * 0.5 * (invR0[0] + invR0[1])])
        result = scipy.optimize.minimize(
            lambda v: -captured(wStart * np.exp(v[0]), v[1] / phaseScale), start, method="Nelder-Mead",
            options={"xatol": 1e-6, "fatol": 1e-12 * totalPower, "initial_simplex": start + np.array([[0, 0], [0.2, 0], [0, 0.5]])})
        w = float(wStart * np.exp(result.x[0]))
        invR = float(result.x[1] / phaseScale)
        components = [F * uncurve(invR) for F in flat]
        modes = inceGaussianModes(maxOrder)

        def project(eps):
            grid = _EllipticGrid(X, Y, w, eps)
            c = np.empty((len(components), len(modes)), dtype=np.complex128)
            for j, mode in enumerate(modes):
                u = grid.mode(*mode)
                for i, G in enumerate(components):
                    c[i, j] = np.vdot(u, G)
            return c

        def concentration(logEps):
            return _concentration(np.sum(np.square(np.abs(project(10.0 ** logEps))), axis=0))

        if ellipticity is None:
            logGrid = np.linspace(-2.0, 2.0, 17)
            scores = [concentration(le) for le in logGrid]
            best = int(np.argmax(scores))
            lo, hi = logGrid[max(best - 1, 0)], logGrid[min(best + 1, logGrid.size - 1)]
            result = scipy.optimize.minimize_scalar(lambda le: -concentration(le), bounds=(lo, hi),
                                                    method="bounded", options={"xatol": 1e-3})
            logEps = result.x if -result.fun > scores[best] else logGrid[best]
            ellipticity = float(10.0 ** logEps)
        elif ellipticity <= 0.0:
            raise ValueError("ellipticity must be > 0")

        c = project(ellipticity)
        grid = _EllipticGrid(X, Y, w, ellipticity)
        fields = [np.zeros(self.shape, dtype=np.complex128) for _ in components]
        for j, mode in enumerate(modes):
            u = grid.mode(*mode)
            for i in range(len(components)):
                fields[i] += c[i, j] * u
        back = uncurve(invR).conj() * toFlat.conj()  # to the ZBF phase reference
        fields = [F * back for F in fields]

        return InceGaussianFit(
            ellipticity=float(ellipticity), waist=w, radiusOfCurvature=float(1.0 / invR) if invR else np.inf,
            modes=modes, xCoefficients=c[0], yCoefficients=c[1] if self.yIsPolarized else None,
            Ex=fields[0], Ey=fields[1] if self.yIsPolarized else None, totalPower=totalPower)

    def readBeamFile(self) -> tuple:
        """
        Reads a Zemax Beam file and loads it in memory.

        Returns:
            version (int): File format version number
            nx (int): Number of x samples
            ny (int): Number of y samples
            isPolarized (bool): Does the beam have an E-field component in y?
            units (int): Units of the beam, 0 = mm, 1 = cm, 2 = in, 3 = m
            dx (float): x direction spacing between points
            dy (float): y direction spacing between points
            zposition_x (float): z position relative to the pilot beam waist, x direction
            rayleigh_x (float): Rayleigh range of the pilot beam, x direction
            waist_x (float): Waist of the pilot beam, x direction
            zposition_y (float): z position relative to the pilot beam waist, y direction
            rayleigh_y (float): Rayleigh range of the pilot beam, y direction
            waist_y (float): Waist of the pilot beam, y direction
            wavelength (float): Wavelength in beam units in the current medium.
            index (float): Index of refraction in the current medium
            receiverEfficiency (float): Receiver efficiency. Zero if fiber coupling is not computed
            systemEfficiency (float): System efficiency. Zero if fiber coupling is not computed.
            Ex (np.ndarray): Complex electric field, x direction, complex128 of shape (ny, nx)
            Ey (np.ndarray | None): Complex electric field, y direction, complex128 of shape (ny, nx), None if not polarized
        """
        with open(str(self._filename), "rb") as f:
            version = unpack("<i", f.read(4))[0]
            nx = unpack("<i", f.read(4))[0]
            ny = unpack("<i", f.read(4))[0]
            isPolarized = unpack("<i", f.read(4))[0]
            units = unpack("<i", f.read(4))[0]
            f.read(16)  # unused
            dx = unpack("<d", f.read(8))[0]
            dy = unpack("<d", f.read(8))[0]
            zposition_x = unpack("<d", f.read(8))[0]
            rayleigh_x = unpack("<d", f.read(8))[0]
            waist_x = unpack("<d", f.read(8))[0]
            zposition_y = unpack("<d", f.read(8))[0]
            rayleigh_y = unpack("<d", f.read(8))[0]
            waist_y = unpack("<d", f.read(8))[0]
            wavelength = unpack("<d", f.read(8))[0]
            index = unpack("<d", f.read(8))[0]
            receiverEfficiency = unpack("<d", f.read(8))[0]
            systemEfficiency = unpack("<d", f.read(8))[0]
            f.read(64)  # 8 empty doubles
            # Image array: Ex real for point 1, Ex imaginary for point 1, Ex real for point 2, etc.
            # Interleaved little-endian doubles (real, imag) are exactly the complex128 '<c16' layout.
            Ex = np.frombuffer(f.read(16 * nx * ny), dtype="<c16").reshape(ny, nx).astype(np.complex128)
            if isPolarized:
                Ey = np.frombuffer(f.read(16 * nx * ny), dtype="<c16").reshape(ny, nx).astype(np.complex128)
            else:
                Ey = None

        return (version, nx, ny, isPolarized, units, dx, dy, zposition_x, rayleigh_x, waist_x, zposition_y, rayleigh_y, waist_y, wavelength, index, receiverEfficiency, systemEfficiency, Ex, Ey)

    def writeBeamFile(self, newFilename=None):
        """
        Writes the current ZBF object back to disk.

        Args:
            newFilename (Path | str | None, optional): Filename to write the ZBF object back to. If None, overwrites the original ZBF file. default=None


        Ref: https://ansyshelp.ansys.com/public/account/secured?returnURL=%2Fpublic%2FViews%2FSecured%2FZemax%2Fv251%2Fen%2FOpticStudio_User_Guide%2FOpticStudio_Help%2Ftopics%2FZemax_Beam_File_ZBF_Binary_Format.html
        """
        isPolarized = int(self.yIsPolarized)

        if newFilename is None:
            newFilename = self._filename
        with open(str(newFilename), "wb") as f:
            # Header
            f.write(pack("<i", self._version))
            f.write(pack("<i", self._nx))
            f.write(pack("<i", self._ny))
            f.write(pack("<i", isPolarized))
            f.write(pack("<i", self._units))

            # 16 unused bytes
            f.write(b'\x00' * 16)

            f.write(pack("<d", self._dx))
            f.write(pack("<d", self._dy))
            f.write(pack("<d", self._zposition_x))
            f.write(pack("<d", self._rayleigh_x))
            f.write(pack("<d", self._waist_x))
            f.write(pack("<d", self._zposition_y))
            f.write(pack("<d", self._rayleigh_y))
            f.write(pack("<d", self._waist_y))
            f.write(pack("<d", self._wavelength))
            f.write(pack("<d", self._index))
            f.write(pack("<d", self._receiverEfficiency))
            f.write(pack("<d", self._systemEfficiency))

            # 8 unused doubles (64 bytes)
            f.write(b'\x00' * 64)

            # Ex data, then Ey data if polarized: interleaved (real, imag) little-endian doubles
            f.write(np.ascontiguousarray(self._Ex, dtype="<c16").tobytes())
            if isPolarized:
                f.write(np.ascontiguousarray(self._Ey, dtype="<c16").tobytes())

            self._filename = Path(newFilename).expanduser().resolve()
            if not self._filename.exists():
                raise RuntimeError(f"ZBF File not properly written at {self._filename}")

    def __str__(self):
        """
        Return a string representation of the ZBF object. Used for print(zbf)
        """
        bu2mm = self.beamUnitsToMillimeters
        zbf_str = f"\n*** ZBF file {self._filename} ***"
        zbf_str += f"\nSampling {self._nx}x{self._ny}, X Width = {self.xWidth:.6f} mm, Y Width = {self.yWidth:.6f} mm"
        zbf_str += f"\nBeam Wavelength is {self.wavelength:.6f} µm in the medium with Refractive Index {self._index:.4f}"
        zbf_str += f"\nPeak Irradiance = {self.peakIrradiance} W/mm², Total Power = {self.totalPower} W"
        Px = np.sum(np.square(np.abs(self._Ex)))
        Py = np.sum(np.square(np.abs(self._Ey))) if self._Ey is not None else 0.0
        Ptot = Px + Py
        if Ptot > 0.0:
            zbf_str += f"\nPolarization {100.0 * Px / Ptot:.1f} % in x, {100.0 * Py / Ptot:.1f} % in y"
        else:
            zbf_str += "\nPolarization undefined (zero E-field)"
        zbf_str += f"\nPilot Beam in X: Waist = {self._waist_x * bu2mm} mm, Rayleigh Range = {self._rayleigh_x * bu2mm} mm, Z Position = {self._zposition_x * bu2mm} mm"
        zbf_str += f"\nPilot Beam in Y: Waist = {self._waist_y * bu2mm} mm, Rayleigh Range = {self._rayleigh_y * bu2mm} mm, Z Position = {self._zposition_y * bu2mm} mm"
        zbf_str += f"\nReceiver efficiency = {self._receiverEfficiency}, System efficiency = {self._systemEfficiency}"
        return zbf_str
