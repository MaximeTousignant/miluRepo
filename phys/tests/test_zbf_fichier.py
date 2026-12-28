"""
Le format binaire : lecture, écriture, aller-retour, unités, conventions d'axes.
"""

import warnings

import numpy as np
import pytest

from conftest import TAILLE_ENTETE, ecrire_zbf


def motif(nx, ny):
    """Ex[j, i] = i + j·1j : chaque point porte ses propres indices."""
    i = np.arange(nx)[None, :]
    j = np.arange(ny)[:, None]
    return (i + 1j * j).astype(complex)


def test_import_sans_avertissement():
    """ZBF.py ne doit rien importer de déprécié (scipy.odr disparaît avec SciPy 1.19)."""
    import importlib
    import sys

    for nom in [n for n in sys.modules if n == "ZBF" or n.startswith("scipy.odr")]:
        del sys.modules[nom]  # sinon un module déjà importé ne réémet pas son avertissement
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        importlib.import_module("ZBF")


def test_entete_lu_champ_par_champ(fabrique):
    """Chaque double de l'en-tête a une valeur distincte : un décalage ou une permutation se voit."""
    zbf = fabrique(motif(8, 4), units=0, dx=0.5, dy=0.25, zx=1.5, zRx=2.5, wx=3.5, zy=4.5, zRy=5.5, wy=6.5,
                   lam=7.5e-4, index=1.25, recepteur=0.125, systeme=0.0625, version=1, inutilises=(9, 9, 9, 9))
    assert zbf._version == 1
    assert zbf.shape == (4, 8)
    assert (zbf.ySampleSize, zbf.xSampleSize) == (4, 8)
    assert zbf.spacing == (0.25, 0.5)
    assert zbf.distanceFromWaist == (4.5, 1.5)
    assert zbf.rayleigh == (5.5, 2.5)
    assert zbf.waist == (6.5, 3.5)
    assert zbf.wavelength == pytest.approx(0.75)  # µm
    assert zbf.refractiveIndex == 1.25
    assert zbf._receiverEfficiency == 0.125
    assert zbf._systemEfficiency == 0.0625


def test_ordre_des_echantillons(fabrique):
    """x varie le plus vite : Ex[j, i] est le point (x_i, y_j)."""
    zbf = fabrique(motif(8, 4), Ey=2.0 * motif(8, 4))
    np.testing.assert_array_equal(zbf.Ex, motif(8, 4))
    np.testing.assert_array_equal(zbf.Ey, 2.0 * motif(8, 4))
    assert zbf.Ex.dtype == np.complex128


def test_non_polarise(fabrique):
    zbf = fabrique(motif(8, 4))
    assert zbf._Ey is None
    assert zbf.isPolarized == (False, True)
    assert zbf.isPolarized3 == (False, False, True)
    np.testing.assert_array_equal(zbf.Ey, np.zeros((4, 8)))
    assert zbf.Ey.dtype == np.complex128


def test_polarise(fabrique):
    zbf = fabrique(motif(8, 4), Ey=np.zeros((4, 8)))
    assert zbf.isPolarized == (True, True)  # le drapeau du fichier fait foi, même si Ey est nul


def test_proprietes_renvoient_des_copies(fabrique):
    zbf = fabrique(motif(8, 4), Ey=motif(8, 4))
    zbf.Ex[0, 0] = 99
    zbf.Ey[0, 0] = 99
    assert zbf.Ex[0, 0] == 0 and zbf.Ey[0, 0] == 0


@pytest.mark.parametrize("polarise", [False, True])
def test_aller_retour_octet_pres(fabrique, tmp_path, polarise):
    """Lire puis réécrire sans rien changer redonne le même fichier, octet pour octet."""
    Ey = 3.0 * motif(8, 4) if polarise else None
    ecrire_zbf(tmp_path / "source.zbf", motif(8, 4), Ey, zx=1.0, zRx=2.0, wx=3.0, zy=4.0, zRy=5.0, wy=6.0,
               recepteur=0.5, systeme=0.25)
    from ZBF import ZBF

    zbf = ZBF(tmp_path / "source.zbf")
    zbf.writeBeamFile(tmp_path / "copie.zbf")
    source = (tmp_path / "source.zbf").read_bytes()
    copie = (tmp_path / "copie.zbf").read_bytes()
    assert len(copie) == TAILLE_ENTETE + 16 * 8 * 4 * (2 if polarise else 1)
    assert copie == source
    assert zbf.name == "copie.zbf"


def test_ecriture_conserve_les_modifications(fabrique, tmp_path):
    from ZBF import ZBF

    zbf = fabrique(motif(8, 4) + 1.0)
    zbf.setTotalPower(2.0)
    zbf.writeBeamFile(tmp_path / "modifie.zbf")
    relu = ZBF(tmp_path / "modifie.zbf")
    assert relu.totalPower == pytest.approx(2.0)
    np.testing.assert_allclose(relu.Ex, zbf.Ex)


def test_ecriture_sur_place(fabrique):
    from ZBF import ZBF

    zbf = fabrique(motif(8, 4) + 1.0, nom="sur_place.zbf")
    zbf.setTotalPower(5.0)
    zbf.writeBeamFile()
    assert ZBF(zbf._filename).totalPower == pytest.approx(5.0)


@pytest.mark.parametrize("units, facteur", [(0, 1.0), (1, 10.0), (2, 25.4), (3, 1000.0)])
def test_unites(fabrique, units, facteur):
    zbf = fabrique(motif(8, 4), units=units, dx=0.5, dy=0.25, zx=1.0, zRx=2.0, wx=3.0, zy=4.0, zRy=5.0, wy=6.0,
                   lam=1e-3)
    assert zbf.beamUnitsToMillimeters == facteur
    assert zbf.spacing == pytest.approx((0.25 * facteur, 0.5 * facteur))
    assert zbf.waist == pytest.approx((6.0 * facteur, 3.0 * facteur))
    assert zbf.rayleigh == pytest.approx((5.0 * facteur, 2.0 * facteur))
    assert zbf.distanceFromWaist == pytest.approx((4.0 * facteur, 1.0 * facteur))
    assert zbf.wavelength == pytest.approx(1e-3 * facteur * 1000.0)
    # L'irradiance est par mm², quelle que soit l'unité du fichier
    assert np.sum(zbf.irradiance) * zbf.xSpacing * zbf.ySpacing == pytest.approx(zbf.totalPower)


def test_unite_inconnue(fabrique):
    zbf = fabrique(motif(8, 4), units=4)
    with pytest.raises(ValueError):
        zbf.beamUnitsToMillimeters


def test_axes_et_conventions_numpy(fabrique):
    """Tuples dans l'ordre numpy : (y, x) et (z, y, x)."""
    zbf = fabrique(motif(16, 8), dx=0.5, dy=0.25)
    assert zbf.x[16 // 2] == 0.0 and zbf.y[8 // 2] == 0.0
    np.testing.assert_allclose(np.diff(zbf.x), 0.5)
    np.testing.assert_allclose(np.diff(zbf.y), 0.25)
    assert zbf.coordinates[0].shape == (8,)
    assert zbf.coordinates[1].shape == (16,)
    assert zbf.width == ((8 - 1) * 0.25, (16 - 1) * 0.5)
    assert zbf.shape3 == (1, 8, 16)
    assert zbf.spacing3 == (0.0, 0.25, 0.5)
    assert zbf.width3 == (0.0, zbf.yWidth, zbf.xWidth)
    assert [c.shape for c in zbf.coordinates3] == [(1,), (8,), (16,)]
    Y, X = np.meshgrid(*zbf.coordinates, indexing="ij")
    assert Y.shape == zbf.shape
    gy, gx = np.gradient(zbf.Ex, *zbf.spacing)
    np.testing.assert_allclose(gx, 1.0 / 0.5)  # Ex = i + j·1j
    np.testing.assert_allclose(gy, 1j / 0.25)


def test_str(fabrique):
    texte = str(fabrique(motif(8, 4) + 1.0, Ey=motif(8, 4)))
    assert "Sampling 8x4" in texte and "Polarization" in texte
    assert "undefined" in str(fabrique(np.zeros((4, 8))))


def test_fichier_tronque(tmp_path):
    from ZBF import ZBF

    chemin = ecrire_zbf(tmp_path / "tronque.zbf", motif(8, 4))
    chemin.write_bytes(chemin.read_bytes()[:-16])
    with pytest.raises(ValueError):
        ZBF(chemin)
