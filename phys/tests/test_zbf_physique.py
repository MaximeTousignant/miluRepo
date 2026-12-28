"""
La physique : puissance, irradiance, phase, faisceau pilote, inversion de propagation, rééchantillonnage.
"""

import numpy as np
import pytest

from conftest import DX, DY, LAM, N, W0X, W0Y, erreur_relative, gaussien, rayleigh

ZRX = rayleigh(W0X)  # ≈ 31.4 mm
ZRY = rayleigh(W0Y)  # ≈ 15.4 mm


# --- Puissance et irradiance ------------------------------------------------------------------------------------

def test_puissance_totale(fabrique):
    Ex = np.full((4, 8), 1.0 + 1.0j)
    Ey = np.full((4, 8), 0.5)
    zbf = fabrique(Ex, Ey)
    assert zbf.totalPower == pytest.approx(32 * (2.0 + 0.25))


def test_irradiance_integree_vaut_la_puissance(faisceau):
    zbf = faisceau(0.0)
    assert np.sum(zbf.irradiance) * DX * DY == pytest.approx(zbf.totalPower)
    assert zbf.peakIrradiance == pytest.approx(np.max(zbf.irradiance))


def test_set_total_power(faisceau):
    zbf = faisceau(0.0, Ey=1j * gaussien(N, N, DX, DY, W0X, W0Y, 0.0))
    phase = zbf.phase
    utile = zbf.irradiance > 1e-12 * zbf.peakIrradiance  # ailleurs le champ s'annule, la phase n'a plus de sens
    zbf.setTotalPower(3.0)
    assert zbf.totalPower == pytest.approx(3.0)
    np.testing.assert_allclose(zbf.phase[utile], phase[utile], atol=1e-12)  # un réel positif ne touche pas la phase


def test_set_peak_irradiance(faisceau):
    zbf = faisceau(0.0)
    zbf.setPeakIrradiance(7.0)
    assert zbf.peakIrradiance == pytest.approx(7.0)


@pytest.mark.parametrize("setter", ["setTotalPower", "setPeakIrradiance"])
def test_reglages_refuses(fabrique, setter):
    zbf = fabrique(np.ones((4, 8)))
    with pytest.raises(ValueError):
        getattr(zbf, setter)(-1.0)
    nul = fabrique(np.zeros((4, 8)))
    getattr(nul, setter)(0.0)  # zéro vers zéro : permis
    with pytest.raises(ValueError):
        getattr(nul, setter)(1.0)


def test_poynting(faisceau):
    zbf = faisceau(0.0)
    np.testing.assert_array_equal(zbf.zPoynting, zbf.irradiance)
    assert not np.any(zbf.xPoynting) and not np.any(zbf.yPoynting)
    assert [p.shape for p in zbf.poynting3] == [zbf.shape] * 3
    assert zbf.poynting[1] is not None


def test_champ_E(fabrique):
    zbf = fabrique(np.ones((4, 8)))
    Ex, Ey, Ez = zbf.E
    assert Ex.shape == Ey.shape == Ez.shape == (4, 8)
    assert not np.any(Ez) and not np.any(Ey)


def test_phase(fabrique):
    phi = np.linspace(-3.0, 3.0, 32).reshape(4, 8)
    zbf = fabrique(np.exp(1j * phi))
    np.testing.assert_allclose(zbf.phase, phi, atol=1e-12)
    # Ex et Ey en phase : la phase commune
    zbf = fabrique(np.exp(1j * phi), Ey=2.0 * np.exp(1j * phi))
    np.testing.assert_allclose(zbf.phase, phi, atol=1e-12)
    # Ey domine : la phase pondérée penche vers celle de Ey
    zbf = fabrique(0.1 * np.ones((4, 8)), Ey=np.full((4, 8), 1j))
    assert np.all(zbf.phase > np.pi / 2 * 0.95)


# --- Faisceau pilote --------------------------------------------------------------------------------------------

def test_demi_angles_lus_du_fichier(faisceau):
    zbf = faisceau(0.0)
    assert zbf.xHalfAngle == pytest.approx(np.arctan(W0X / ZRX))
    assert zbf.yHalfAngle == pytest.approx(np.arctan(W0Y / ZRY))
    assert zbf.halfAngle == (zbf.yHalfAngle, zbf.xHalfAngle)


@pytest.mark.parametrize("z", [0.0, 0.5 * ZRX, ZRX * 1.5, 3.0 * ZRX, -3.0 * ZRX])
def test_set_pilot_beam_retrouve_le_faisceau(faisceau, z):
    """Un gaussien connu, pilote effacé : setPilotBeam retrouve waist, Rayleigh et demi-angles, axe par axe."""
    zbf = faisceau(z, pilote=False)
    zbf.setPilotBeam(z)
    assert zbf.waist == pytest.approx((W0Y, W0X), rel=1e-2)
    assert zbf.rayleigh == pytest.approx((ZRY, ZRX), rel=2e-2)
    assert zbf.distanceFromWaist == (z, z)
    assert zbf.halfAngle == pytest.approx((LAM / (np.pi * W0Y), LAM / (np.pi * W0X)), rel=1e-2)
    # Après setPilotBeam, le champ stocké suit la référence de phase Zemax de son nouveau pilote
    attendu = gaussien(N, N, DX, DY, W0X, W0Y, z)
    assert erreur_relative(zbf.Ex, attendu) < 2e-2


def test_set_pilot_beam_conserve_le_module(faisceau):
    zbf = faisceau(3.0 * ZRX)
    module = np.abs(zbf.Ex)
    zbf.setPilotBeam(3.0 * ZRX)
    np.testing.assert_allclose(np.abs(zbf.Ex), module, atol=1e-12)


def test_set_pilot_beam_unites(fabrique):
    """Fichier en cm : zposition_mm reste en mm, et les propriétés rendent des mm."""
    z = 3.0 * ZRX
    Ex = gaussien(N, N, DX / 10, DY / 10, W0X / 10, W0Y / 10, z / 10, lam=LAM / 10, stocke=False)
    zbf = fabrique(Ex, units=1, dx=DX / 10, dy=DY / 10, lam=LAM / 10)
    zbf.setPilotBeam(z)
    assert zbf.distanceFromWaist == pytest.approx((z, z))
    assert zbf.waist == pytest.approx((W0Y, W0X), rel=1e-2)
    assert zbf.rayleigh == pytest.approx((ZRY, ZRX), rel=2e-2)


def test_set_pilot_beam_puissance_nulle(fabrique):
    zbf = fabrique(np.zeros((32, 32)), lam=LAM)
    zbf.setPilotBeam(0.0)
    assert zbf.waist == (0.0, 0.0) and zbf.rayleigh == (0.0, 0.0) and zbf.halfAngle == (0.0, 0.0)


def test_set_pilot_beam_sans_longueur_d_onde(fabrique):
    with pytest.raises(ValueError):
        fabrique(np.ones((32, 32)), lam=0.0).setPilotBeam(0.0)


# --- Inversion de propagation -----------------------------------------------------------------------------------

@pytest.mark.parametrize("z", [0.5 * ZRX, 3.0 * ZRX])
def test_inversion(faisceau, z):
    """Inverser un faisceau divergent à +z donne le faisceau convergent à -z."""
    zbf = faisceau(z)
    zbf.reversePropagationDirection()
    assert zbf.distanceFromWaist == pytest.approx((-z, -z))
    assert zbf.waist == pytest.approx((W0Y, W0X), rel=1e-2)
    attendu = gaussien(N, N, DX, DY, W0X, W0Y, -z)
    assert erreur_relative(zbf.Ex, attendu) < 2e-2


@pytest.mark.parametrize("z", [0.5 * ZRX, 3.0 * ZRX])
def test_double_inversion(faisceau, z):
    zbf = faisceau(z, Ey=0.5j * gaussien(N, N, DX, DY, W0X, W0Y, z))
    Ex, Ey = zbf.Ex, zbf.Ey
    zbf.reversePropagationDirection()
    zbf.reversePropagationDirection()
    assert zbf.distanceFromWaist == pytest.approx((z, z))
    assert erreur_relative(zbf.Ex, Ex) < 2e-2
    assert erreur_relative(zbf.Ey, Ey) < 2e-2


def test_inversion_avec_nouvelle_position(faisceau):
    z = 3.0 * ZRX
    zbf = faisceau(z)
    zbf.setPilotBeam(-2.0 * ZRX, reverse=True)
    assert zbf.distanceFromWaist == pytest.approx((-2.0 * ZRX, -2.0 * ZRX))


# --- Rééchantillonnage ------------------------------------------------------------------------------------------

def _grille_resample(zbf):
    """Le champ analytique sur la grille choisie par resampleWindow, E_ZBF ∝ sqrt(dx dy)."""
    echelle = np.sqrt(zbf._dx * zbf._dy / (DX * DY))
    return echelle * gaussien(zbf.xSampleSize, zbf.ySampleSize, zbf._dx, zbf._dy, W0X, W0Y, zbf.xDistanceFromWaist)


@pytest.mark.parametrize("n", [64, 128, 512])
def test_resample_au_waist(faisceau, n):
    zbf = faisceau(0.0)
    P = zbf.totalPower
    zbf.resampleWindow(n)
    assert zbf.shape == (n, n)
    assert zbf.totalPower == pytest.approx(P, rel=2e-2)
    assert erreur_relative(zbf.Ex, _grille_resample(zbf)) < 2e-2


@pytest.mark.parametrize("z", [0.5 * ZRX, 3.0 * ZRX])
def test_resample_hors_du_waist(faisceau, z):
    """Le gaussien de prolongement doit raccorder le champ réel, quelle que soit la distance au waist."""
    zbf = faisceau(z)
    P = zbf.totalPower
    zbf.resampleWindow(128)
    assert zbf.totalPower == pytest.approx(P, rel=2e-2)
    assert erreur_relative(zbf.Ex, _grille_resample(zbf)) < 2e-2


def test_resample_tailles_refusees(faisceau):
    zbf = faisceau(0.0)
    for n in (16, 100, 16384):
        with pytest.raises(ValueError):
            zbf.resampleWindow(n)


def test_resample_sans_pilote(faisceau):
    with pytest.raises(ValueError):
        faisceau(0.0, pilote=False).resampleWindow(64)


def test_resample_reload_sans_pilote_dans_le_fichier(faisceau):
    """reload=True relit le pilote du fichier ; s'il n'y en a pas, erreur claire et objet intact."""
    zbf = faisceau(0.0, pilote=False)  # le fichier n'a pas de pilote
    zbf.setPilotBeam(0.0)
    zbf.setTotalPower(2.0)
    avant = {cle: (v.copy() if isinstance(v, np.ndarray) else v) for cle, v in vars(zbf).items()}
    with pytest.raises(ValueError, match="Undefined pilot beam in .*setPilotBeam and writeBeamFile"):
        zbf.resampleWindow(128, reload=True)
    for cle, v in avant.items():
        np.testing.assert_array_equal(getattr(zbf, cle), v)
    zbf.resampleWindow(128)  # sans reload, le pilote posé par setPilotBeam sert
    assert zbf.shape == (128, 128)


def test_resample_reload_prend_le_pilote_du_fichier(faisceau):
    """resampleWindow ne pose jamais le pilote : avec reload=True, c'est celui du fichier."""
    zbf = faisceau(0.0)
    fichier = (zbf.waist, zbf.rayleigh)
    zbf.setPilotBeam(0.5 * ZRX)
    assert zbf.distanceFromWaist != (0.0, 0.0)
    zbf.resampleWindow(128, reload=True)
    assert (zbf.waist, zbf.rayleigh, zbf.distanceFromWaist) == (*fichier, (0.0, 0.0))


def test_resample_reload_aller_retour(faisceau):
    """
    Descendre puis remonter avec reload=True ne perd pas d'information sur la forme du champ.
    La puissance, elle, est celle d'avant l'appel (reload la reporte) : on compare à puissance égale.
    """
    zbf = faisceau(0.0)
    zbf.resampleWindow(64)
    P = zbf.totalPower
    zbf.resampleWindow(256, reload=True)
    autre = faisceau(0.0)
    autre.setTotalPower(P)
    autre.resampleWindow(256)
    assert erreur_relative(zbf.Ex, autre.Ex) < 1e-12
