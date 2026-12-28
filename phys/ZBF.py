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


from pathlib import Path
import numpy as np
import scipy
import matplotlib.pyplot as plt
from scipy.odr import quadratic
from struct import unpack, pack


class ZBF:
    def __init__(self, filename: Path | str):
        self._filename = Path(filename).expanduser().resolve()
        (version, nx, ny, isPolarized, units, dx, dy, zposition_x, rayleigh_x, waist_x, zposition_y, rayleigh_y, waist_y,
         wavelength, index, receiverEfficiency, systemEfficiency, Ex_real, Ex_imag, Ey_real, Ey_imag) = self.readBeamFile()
        self._version: int = version
        self._nx: int = nx
        self._ny: int = ny
        self._isPolarized: bool = isPolarized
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
        self._Ex_real = np.asarray(Ex_real)
        self._Ex_imag = np.asarray(Ex_imag)
        self._Ey_real = np.asarray(Ey_real)
        self._Ey_imag = np.asarray(Ey_imag)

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

    @property
    def isPolarized(self) -> bool:
        """
        Returns:
            (bool): Has E-field in the y direction?
        """
        return self._isPolarized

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
    def sampleSize(self) -> int:
        """
        Note: If nx not equal ny, use shape instead.

        Returns:
             (int): number of sampling points in one direction assuming equal sampling in x and y
        """
        return self._nx  # assumes nx == ny

    @property
    def shape(self) -> tuple[int, int]:
        """
        Returns:
             (int, int): ny, nx
        """
        return self._Ex_real.shape

    @property
    def x(self) -> np.ndarray[tuple[int], np.dtype[np.float64]]:
        """
        Sample points positions in mm in the x direction
        """
        return (np.arange(self._nx) - self._nx // 2) * self._dx * self.beamUnitsToMillimeters

    @property
    def y(self) -> np.ndarray[tuple[int], np.dtype[np.float64]]:
        """
        Sample points positions in mm in the y direction
        """
        return (np.arange(self._ny) - self._ny // 2) * self._dy * self.beamUnitsToMillimeters

    @property
    def xWidth(self) -> float:
        """
        Window width in mm in the x direction
        """
        return (self._nx-1) * self._dx * self.beamUnitsToMillimeters

    @property
    def yWidth(self) -> float:
        """
        Window width in mm in the y direction
        """
        return (self._ny - 1) * self._dy * self.beamUnitsToMillimeters

    @property
    def Ex(self) -> np.ndarray[tuple[int, int], np.dtype[np.float64]]:
        """
        Complex E-field in x
        """
        return self._Ex_real + 1j * self._Ex_imag

    @property
    def Ey(self) -> np.ndarray[tuple[int, int], np.dtype[np.float64]]:
        """
        Complex E-field in y
        """
        return self._Ey_real + 1j * self._Ey_imag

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
        return np.sum(np.square(self._Ex_real) + np.square(self._Ex_imag)
                      + np.square(self._Ey_real) + np.square(self._Ey_imag))

    def setTotalPower(self, newTotalPower):
        """
        Sets total power in Watts

        Args:
            newTotalPower (float): Total power in Watts
        """
        oldTotalPower = self.totalPower
        if oldTotalPower == 0.0:
            return
        scalingFactor = np.sqrt(newTotalPower / oldTotalPower)
        self._Ex_real *= scalingFactor
        self._Ex_imag *= scalingFactor
        self._Ey_real *= scalingFactor
        self._Ey_imag *= scalingFactor

    @property
    def irradiance(self):
        """
        Irradiance, the Poynting vector norm, in Watts/mm²
        """
        pixelSquare_mm2 = self._dx * self._dy * self.beamUnitsToMillimeters ** 2
        return (np.square(self._Ex_real) + np.square(self._Ex_imag)
                + np.square(self._Ey_real) + np.square(self._Ey_imag)) / pixelSquare_mm2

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
            newPeakIrradiance (float): Max value in the irradiance in Watts/mm²
        """
        oldPeakIrradiance = self.peakIrradiance
        if oldPeakIrradiance == 0.0:
            return
        scalingFactor = np.sqrt(newPeakIrradiance / oldPeakIrradiance)
        self._Ex_real *= scalingFactor
        self._Ex_imag *= scalingFactor
        self._Ey_real *= scalingFactor
        self._Ey_imag *= scalingFactor

    @property
    def phase(self):
        """
        Phase of the E-field.

        Note:
             For mixed polarization field, the phase is the intensity-weighted phasor average
        """
        if not self._isPolarized:
            return np.arctan2(self._Ex_imag, self._Ex_real)
        else:
            # Intensity-weighted phasor average
            phi_x = np.arctan2(self._Ex_imag, self._Ex_real)
            phi_y = np.arctan2(self._Ey_imag, self._Ey_real)
            Ix = np.square(self._Ex_real) + np.square(self._Ex_imag)
            Iy = np.square(self._Ey_real) + np.square(self._Ey_imag)
        return np.angle(Ix * np.exp(1j * phi_x) + Iy * np.exp(1j * phi_y))

    @staticmethod
    def _getIrradianceMask(irr, cutoff):
        irrMask = irr > cutoff * np.max(irr)
        return np.logical_or(irrMask, scipy.ndimage.binary_fill_holes(irrMask))

    def display(self, title=None, polarization="xy"):
        """
        Displays irradiance and phase

        Args:
            title (str | None, optional): Title of the figure. If None, the title is the name of the file. default=None
            polarization (str, optional): {'x', 'y', 'xy'} Field Polarization to display. If zbf.isPolarized=False, this argument is ignored and the 'x' option is displayed. default='xy'
        """
        # Get axes
        x = self.x
        y = self.y

        # Get values
        polarization = polarization.casefold()
        title_suffix = ""
        if not self._isPolarized or polarization == "x":
            pixelSquare_mm2 = self._dx * self._dy * self.beamUnitsToMillimeters ** 2
            irr =  (np.square(self._Ex_real) + np.square(self._Ex_imag)) / pixelSquare_mm2
            phi = np.arctan2(self._Ex_imag, self._Ex_real)
            title_suffix = " - X Polarization"
        elif polarization == "y":
            pixelSquare_mm2 = self._dx * self._dy * self.beamUnitsToMillimeters ** 2
            irr = (np.square(self._Ey_real) + np.square(self._Ey_imag)) / pixelSquare_mm2
            phi = np.arctan2(self._Ey_imag, self._Ey_real)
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

    def _flatToSpericalPhaseShift(self):
        """
        If |z| > zR, multiplies by exp(j k r² / (2 R(z)) to change the phase reference from flat (cartesian) plane to spherical surface.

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
            phaseShift *= np.exp(1j * 0.5 * k * invRz_x * np.square(X))

        if self._rayleigh_y > 0.0 and np.abs(self._zposition_y) > self._rayleigh_y:
            invRz_y = self._zposition_y / (self._zposition_y ** 2 + self._rayleigh_y ** 2)
            phaseShift *= np.exp(1j * 0.5 * k * invRz_y * np.square(Y))

        if not np.all(phaseShift == 1.0):
            Ex = self.Ex * phaseShift
            self._Ex_real = Ex.real
            self._Ex_imag = Ex.imag

            if self._isPolarized:
                Ey = self.Ey * phaseShift
                self._Ey_real = Ey.real
                self._Ey_imag = Ey.imag

    def _sphericalToFlatPhaseShift(self):
        """
        If |z| > zR, multiplies by exp(-j k r² / (2 R(z)) to change the phase reference from spherical surface to flat (cartesian) plane.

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
            phaseShift *= np.exp(-1j * 0.5 * k * invRz_x * np.square(X))

        if self._rayleigh_y > 0.0 and np.abs(self._zposition_y) > self._rayleigh_y:
            invRz_y = self._zposition_y / (self._zposition_y ** 2 + self._rayleigh_y ** 2)
            phaseShift *= np.exp(-1j * 0.5 * k * invRz_y * np.square(Y))

        if not np.all(phaseShift == 1.0):
            Ex = self.Ex * phaseShift
            self._Ex_real = Ex.real
            self._Ex_imag = Ex.imag

            if self._isPolarized:
                Ey = self.Ey * phaseShift
                self._Ey_real = Ey.real
                self._Ey_imag = Ey.imag

    @property
    def farfieldHalfAngle(self) -> tuple[float, float]:
        """
        Returns:
            (float, float): half-angle of divergence in radians in x, half-angle of divergence in radians in y
        """
        return self._theta_x, self._theta_y

    def _calculateFarfieldHalfAngle(self) -> tuple[float, float]:
        """
        Calculates far-field D4sigma half-angles of divergence (in radians).

        Note:
            This method expects the phase to be referenced to a flat (cartesian) plane.

        Returns:
            (float, float): theta_x in radians, theta_y in radians
        """
        # Step 1: 2D FFT to get far-field irradiance
        Ex_ff = np.fft.fftshift(np.fft.fft2(np.fft.ifftshift(self.Ex.T), s=(self._ny, self._nx)))
        I_ff = np.abs(Ex_ff) ** 2
        if self._isPolarized:
            Ey_ff = np.fft.fftshift(np.fft.fft2(np.fft.ifftshift(self.Ey.T), s=(self._ny, self._nx)))
            I_ff += np.abs(Ey_ff) ** 2
        I_ff /= np.max(I_ff)  # normalization for numerical accuracy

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
        self._theta_x = float(2.0 * np.sqrt(var_x))
        self._theta_y = float(2.0 * np.sqrt(var_y))

    @property
    def distanceFromWaist(self) -> float:
        """
        Note:
            If zposition_x not equal zposition_y, use zPosition instead.

        Returns:
            (float): distance from beam waist in mm
        """
        bu2mm = self.beamUnitsToMillimeters
        return self._zposition_x * bu2mm  # assumes zposition_x == zposition_y

    @property
    def zPosition(self) -> tuple[float, float]:
        """
        Returns:
            (float, float): (distance from waist x in mm, distance from waist y in mm)
        """
        bu2mm = self.beamUnitsToMillimeters
        return (self._zposition_x * bu2mm, self._zposition_y * bu2mm)

    @property
    def pilotBeam(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """
        Returns:
            ((float, float), (float, float)): (waist x in mm, rayleigh x in mm), (waist y in mm, rayleigh y in mm)
        """
        bu2mm = self.beamUnitsToMillimeters
        return (self._waist_x * bu2mm, self._rayleigh_x * bu2mm), (self._waist_y * bu2mm, self._rayleigh_y * bu2mm)

    def setPilotBeam(self, zposition_mm):
        """
        Sets the pilot beam (gaussian beam fit) parameters using far field calculation.

        Note:
            Automatically sets the correct phase reference (spherical or flat plane) for Zemax.

        Args:
            zposition_mm (floa): z position relative to the pilot beam waist in mm. If None, the z position is not updated.
        """
        if not self._wavelength:
            raise ValueError("Undefined wavelength")

        self._sphericalToFlatPhaseShift()

        self._calculateFarfieldHalfAngle()  # needs phase referenced on flat plane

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

        self._flatToSpericalPhaseShift()

    def resampleWindow(self, newSampleSize, reload=False):
        """
        Sets optimal xWidth and yWidth for Zemax's Physical Optics Propagation algorithm.

        Note:
            Extrapolates using the pilot beam. So the pilot beam needs to be set.

        Args:
            newSampleSize (int): power of 2, min=32, max=8192
            reload (bool, optional): reload from binary file before resampling? default=False
        """
        if not self._wavelength:
            raise ValueError("Undefined wavelength")

        if not self._rayleigh_x or not self._rayleigh_y:
            raise ValueError("Undefined rayleigh distance")

        newSampleSize = int(newSampleSize)
        if newSampleSize < 32 or newSampleSize > 8192 or newSampleSize.bit_count() != 1:
            raise ValueError("newSampleSize must be a power of 2, min 32 max 8192")

        # Reload original file to allow multiple up and down resampling without loss of information
        if reload:
            totalPower = self.totalPower
            self.__init__(self._filename)
            self.setTotalPower(totalPower)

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
        self._Ex_real = interpolate2d(x1, y1, self._Ex_real, x, y) * rescaleFactor
        self._Ex_imag = interpolate2d(x1, y1, self._Ex_imag, x, y) * rescaleFactor
        if self._isPolarized:
            self._Ey_real = interpolate2d(x1, y1, self._Ey_real, x, y) * rescaleFactor
            self._Ey_imag = interpolate2d(x1, y1, self._Ey_imag, x, y) * rescaleFactor
        else:
            self._Ey_real = np.zeros(self.shape)
            self._Ey_imag = np.zeros(self.shape)

        # Calculate gaussian beam approximation
        # Note: We ignore the constant phase term (Gouy phase + jkz) and instead match that of the real beam in (0,0)
        k = 2.0 * np.pi / self._wavelength
        def gaussian(z, w0, zR, r2):
            wz = w0 * np.sqrt(1.0 + (z / zR) ** 2)
            quadraticPhase = 1.0  # Zemax phase reference to a sphere outside rayleig range
            if np.abs(z) <= zR:
                invRz = z / (z ** 2 + zR ** 2)
                quadraticPhase = np.exp(-1j * 0.5 * k * invRz * r2)
            return w0 / wz * np.exp(-r2 / wz ** 2) * quadraticPhase

        gx = gaussian(self._zposition_x, self._waist_x, self._rayleigh_x, np.square(X))
        gy = gaussian(self._zposition_y, self._waist_y, self._rayleigh_y, np.square(Y))
        g = gx * gy

        # Blend interpolated E-field with gaussian beam approximation using irradiance mask
        cutoff = np.exp(-2.0)
        blendPower = 10.0  # higher blend power corresponds to shaper cutoff

        Ix = np.square(self._Ex_real) + np.square(self._Ex_imag)
        if np.any(Ix):
            I0x = np.max(Ix)
            phi0_x = np.arctan2(self._Ex_imag[self._ny // 2, self._nx // 2],
                                self._Ex_real[self._ny // 2, self._nx // 2])
            gEx = np.sqrt(I0x) * g * np.exp(1j * phi0_x)
            irrMask = np.logical_not(self._getIrradianceMask(Ix, cutoff))
            alpha = irrMask * (1.0 - Ix / (I0x * cutoff)) ** blendPower
            self._Ex_real = (1.0 - alpha) * self._Ex_real + alpha * gEx.real
            self._Ex_imag = (1.0 - alpha) * self._Ex_imag + alpha * gEx.imag

        Iy = np.square(self._Ey_real) + np.square(self._Ey_imag)
        if np.any(Iy):
            I0y = np.max(Iy)
            phi0_y = np.arctan2(self._Ey_imag[self._ny // 2, self._nx // 2],
                                self._Ey_real[self._ny // 2, self._nx // 2])
            gEy = np.sqrt(I0y) * g * np.exp(1j * phi0_y)
            irrMask = np.logical_not(self._getIrradianceMask(Iy, cutoff))
            alpha = irrMask * (1.0 - Iy / (I0y * cutoff)) ** blendPower
            self._Ey_real = (1.0 - alpha) * self._Ey_real + alpha * gEy.real
            self._Ey_imag = (1.0 - alpha) * self._Ey_imag + alpha * gEy.imag

    def reversePropagationDirection(self):
        """
        Flips the sign of the imaginary part of the E-field (pi-shift) and also of the zposition of the pilot beam.
        """
        self._zposition_x = -self._zposition_x
        self._zposition_y = -self._zposition_y
        self._Ex_imag = -self._Ex_imag
        self._Ey_imag = -self._Ey_imag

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
            Ex_real (np.ndarray): Electric field, real part, x direction
            Ex_imag (np.ndarray): Electric field, imaginary part, x direction
            Ey_real (np.ndarray): Electric field, real part, y direction
            Ey_imag (np.ndarray): Electric field, imaginary part, y direction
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
            rawx = [unpack("<d", f.read(8))[0] for x in range(2*nx*ny)]
            if isPolarized:
                rawy = [unpack("<d", f.read(8))[0] for y in range(2*nx*ny)]

        # Get Image array
        # Ex Real Value for point 1;
        # Ex Imaginary Value for point 1;
        # Ex Real Value for point 2;
        # Ex Imaginary Value for point 2, etc

        Ex_real = np.asarray(rawx[0::2]).reshape(ny,nx)
        Ex_imag = np.asarray(rawx[1::2]).reshape(ny,nx)
        if isPolarized:
            Ey_real = np.asarray(rawy[0::2]).reshape(ny,nx)
            Ey_imag = np.asarray(rawy[1::2]).reshape(ny,nx)
        else:
            Ey_real = np.zeros((ny,nx))
            Ey_imag = np.zeros((ny,nx))

        return (version, nx, ny, isPolarized, units, dx, dy, zposition_x, rayleigh_x, waist_x, zposition_y, rayleigh_y, waist_y, wavelength, index, receiverEfficiency, systemEfficiency, Ex_real, Ex_imag, Ey_real, Ey_imag)

    def writeBeamFile(self, newFilename=None):
        """
        Writes the current ZBF object back to disk.

        Args:
            newFilename (Path | str | None, optional): Filename to write the ZBF object back to. If None, overwrites the original ZBF file. default=None


        Ref: https://ansyshelp.ansys.com/public/account/secured?returnURL=%2Fpublic%2FViews%2FSecured%2FZemax%2Fv251%2Fen%2FOpticStudio_User_Guide%2FOpticStudio_Help%2Ftopics%2FZemax_Beam_File_ZBF_Binary_Format.html
        """
        isPolarized = int(np.any(self._Ey_real) or np.any(self._Ey_imag))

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

            # Ex data
            rawx = np.empty(2 * self._nx * self._ny, dtype="<f8")
            rawx[0::2] = self._Ex_real.ravel()
            rawx[1::2] = self._Ex_imag.ravel()
            f.write(rawx.tobytes())

            # Ey data if polarized
            if isPolarized:
                rawy = np.empty(2 * self._nx * self._ny, dtype="<f8")
                rawy[0::2] = self._Ey_real.ravel()
                rawy[1::2] = self._Ey_imag.ravel()
                f.write(rawy.tobytes())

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
        Px = np.sum(np.square(self._Ex_real) + np.square(self._Ex_imag))
        Py = np.sum(np.square(self._Ey_real) + np.square(self._Ey_imag))
        Ptot = Px + Py
        zbf_str += f"\nPolarization {100.0 * Px / Ptot:.1f} % in x, {100.0 * Py / Ptot:.1f} % in y"
        zbf_str += f"\nPilot Beam in X: Waist = {self._waist_x * bu2mm} mm, Rayleigh Range = {self._rayleigh_x * bu2mm} mm, Z Position = {self._zposition_x * bu2mm} mm"
        zbf_str += f"\nPilot Beam in Y: Waist = {self._waist_y * bu2mm} mm, Rayleigh Range = {self._rayleigh_y * bu2mm} mm, Z Position = {self._zposition_y * bu2mm} mm"
        zbf_str += f"\nReceiver efficiency = {self._receiverEfficiency}, System efficiency = {self._systemEfficiency}"
        return zbf_str
