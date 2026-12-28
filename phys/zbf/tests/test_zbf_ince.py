"""
Les modes d'Ince-Gauss : polynômes, base, limites Laguerre et Hermite, décomposition d'un ZBF.
"""

import numpy as np
import pytest
from numpy.polynomial.hermite import hermval

from conftest import LAM, W0X, erreur_relative, rayleigh
from zbf import incePolynomial, inceGaussianModes
from zbf.zbf import _EllipticGrid

W = 0.1  # mm, rayon du faisceau de base
ZR = rayleigh(W)


def grille(n=128, d=0.006):
    a = (np.arange(n) - n // 2) * d
    Y, X = np.meshgrid(a, a, indexing="ij")
    return X, Y


def hermite_gauss(X, Y, nx, ny, w=W):
    s = np.sqrt(2.0) * X / w
    t = np.sqrt(2.0) * Y / w
    u = hermval(s, np.eye(nx + 1)[nx]) * hermval(t, np.eye(ny + 1)[ny]) * np.exp(-(s ** 2 + t ** 2) / 2)
    return u / np.linalg.norm(u)


def recouvrement(u, v):
    return abs(np.vdot(u, v)) / (np.linalg.norm(u) * np.linalg.norm(v))


# --- Indices et polynômes ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("ordre", range(7))
def test_nombre_de_modes(ordre):
    modes = inceGaussianModes(ordre)
    assert len(modes) == (ordre + 1) * (ordre + 2) // 2
    assert len(set(modes)) == len(modes)
    for p in range(ordre + 1):
        assert sum(1 for (_, q, _) in modes if q == p) == p + 1
    for parite, p, m in modes:
        assert (p - m) % 2 == 0 and 0 <= m <= p and (parite == "e" or m >= 1)


@pytest.mark.parametrize("eps", [0.01, 1.0, 7.0, 100.0])
@pytest.mark.parametrize("mode", inceGaussianModes(6))
def test_equation_d_ince(mode, eps):
    """y'' + eps sin(2η) y' + (a - p eps cos(2η)) y = 0 : le résidu sans a est proportionnel à y."""
    parite, p, m = mode
    k, A = incePolynomial(parite, p, m, eps)
    eta = np.linspace(0.05, np.pi - 0.05, 400)
    c, s = (np.cos, np.sin) if parite == "e" else (np.sin, lambda v: -np.cos(v))
    y = sum(Aj * c(kj * eta) for kj, Aj in zip(k, A))
    dy = sum(-kj * Aj * s(kj * eta) for kj, Aj in zip(k, A))
    d2y = sum(-kj ** 2 * Aj * c(kj * eta) for kj, Aj in zip(k, A))
    reste = d2y + eps * np.sin(2 * eta) * dy - p * eps * np.cos(2 * eta) * y
    a = -np.dot(reste, y) / np.dot(y, y)
    assert np.max(np.abs(reste + a * y)) < 1e-9 * max(1.0, abs(a))
    assert np.linalg.norm(A) == pytest.approx(1.0)
    assert A[list(k).index(m)] > 0


def test_polynome_limite_circulaire():
    """eps -> 0 : C_p^m -> cos(m η), un seul coefficient."""
    k, A = incePolynomial("e", 6, 2, 1e-8)
    np.testing.assert_allclose(np.abs(A), (k == 2).astype(float), atol=1e-6)


def test_polynome_indices_refuses():
    with pytest.raises(ValueError):
        incePolynomial("e", 3, 2, 1.0)  # p - m impair
    with pytest.raises(ValueError):
        incePolynomial("o", 2, 0, 1.0)  # m = 0 n'existe pas en impair
    with pytest.raises(ValueError):
        incePolynomial("x", 2, 2, 1.0)


# --- Modes sur une grille ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("eps", [0.05, 2.0, 50.0])
def test_base_orthonormee(eps):
    X, Y = grille()
    g = _EllipticGrid(X, Y, W, eps)
    U = np.array([g.mode(*mode).ravel() for mode in inceGaussianModes(6)])
    assert np.all(np.isfinite(U))
    np.testing.assert_allclose(U @ U.T, np.eye(len(U)), atol=1e-6)  # discrétisation


def test_mode_fondamental_est_le_gaussien():
    X, Y = grille()
    u = _EllipticGrid(X, Y, W, 3.0).mode("e", 0, 0)
    assert recouvrement(u, hermite_gauss(X, Y, 0, 0)) == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("eps", [0.05, 2.0, 50.0])
def test_ordre_1_est_hermite_gauss(eps):
    """Ordre 1, toute ellipticité : IG^e_11 ∝ x, IG^o_11 ∝ y (foyers sur l'axe x)."""
    X, Y = grille()
    g = _EllipticGrid(X, Y, W, eps)
    assert recouvrement(g.mode("e", 1, 1), hermite_gauss(X, Y, 1, 0)) == pytest.approx(1.0, abs=1e-10)
    assert recouvrement(g.mode("o", 1, 1), hermite_gauss(X, Y, 0, 1)) == pytest.approx(1.0, abs=1e-10)


@pytest.mark.parametrize("mode", [m for m in inceGaussianModes(5)])
def test_limite_hermite(mode):
    """eps grand : chaque IG d'ordre p est un HG d'ordre p."""
    X, Y = grille()
    u = _EllipticGrid(X, Y, W, 1e4).mode(*mode)
    p = mode[1]
    meilleur = max(recouvrement(u, hermite_gauss(X, Y, nx, p - nx)) for nx in range(p + 1))
    assert meilleur > 0.999


def laguerre_gauss(X, Y, p_radial, l, parite, w=W):
    from scipy.special import eval_genlaguerre

    r2 = 2.0 * (X ** 2 + Y ** 2) / w ** 2
    phi = np.arctan2(Y, X)
    angle = np.cos(l * phi) if parite == "e" else np.sin(l * phi)
    u = r2 ** (l / 2) * eval_genlaguerre(p_radial, l, r2) * np.exp(-r2 / 2) * angle
    return u / np.linalg.norm(u)


@pytest.mark.parametrize("mode", [m for m in inceGaussianModes(5)])
def test_limite_laguerre(mode):
    """eps petit : IG^{e,o}_{p,m} -> LG pair/impair, l = m, indice radial (p - m) / 2."""
    parite, p, m = mode
    X, Y = grille()
    u = _EllipticGrid(X, Y, W, 1e-6).mode(*mode)
    assert recouvrement(u, laguerre_gauss(X, Y, (p - m) // 2, m, parite)) > 0.999


# --- Décomposition d'un ZBF -------------------------------------------------------------------------------------

def rond(faisceau, z, **entete):
    """Gaussien rond (W0X sur les deux axes), pilote exact sauf si l'en-tête le surcharge."""
    return faisceau(z, w0y=W0X, **entete)


@pytest.mark.parametrize("z", [0.0, 0.5 * rayleigh(W0X), 3.0 * rayleigh(W0X)])
def test_fit_gaussien_pur(faisceau, z):
    zbf = rond(faisceau, z)
    fit = zbf.fitInceGaussian(maxOrder=4)
    zR = rayleigh(W0X)
    w = W0X * np.sqrt(1 + (z / zR) ** 2)
    assert fit.powerFraction > 0.999
    assert fit.modes[int(np.argmax(fit.modePower))] == ("e", 0, 0)
    assert fit.concentration > 0.999
    # Le critère (puissance captée jusqu'à maxOrder) est plat autour de l'optimum : un écart relatif δ sur w ne
    # coûte que O(δ^(maxOrder+2)) de puissance. Le waist ajusté n'est donc défini qu'à ~1e-3 près.
    assert fit.waist == pytest.approx(w, rel=1e-2)
    # Même platitude pour la courbure : on la juge par son effet, la phase k w² / 2R au rayon w.
    k = 2.0 * np.pi / LAM
    invR = z / (z ** 2 + zR ** 2)
    assert abs(0.5 * k * w ** 2 * (1.0 / fit.radiusOfCurvature - invR)) < 1e-2
    assert erreur_relative(fit.Ex, zbf.Ex) < 1e-3
    assert fit.yCoefficients is None and fit.Ey is None
    assert fit.coefficients == (None, fit.xCoefficients)
    assert "IG^e_0,0" in str(fit)


def test_fit_puissance_bornee(faisceau):
    """Inégalité de Bessel : la puissance captée ne dépasse jamais la puissance totale."""
    rng = np.random.default_rng(0)
    zbf = rond(faisceau, 0.0)
    zbf._Ex = zbf._Ex * (1 + 0.3 * rng.standard_normal(zbf.shape))
    fit = zbf.fitInceGaussian(maxOrder=4, ellipticity=1.0)
    assert 0.0 < fit.powerFraction <= 1.0 + 1e-9
    assert fit.totalPower == pytest.approx(zbf.totalPower)


def test_fit_polarise(faisceau):
    zbf = rond(faisceau, 0.5 * rayleigh(W0X))
    zbf._Ey = 0.5j * zbf._Ex
    fit = zbf.fitInceGaussian(maxOrder=2)
    np.testing.assert_allclose(fit.yCoefficients, 0.5j * fit.xCoefficients, atol=1e-10)
    assert np.sum(fit.modePower) == pytest.approx(zbf.totalPower, rel=1e-3)
    assert erreur_relative(fit.Ey, zbf.Ey) < 1e-3


def test_fit_hermite_gauss_trouve_la_grande_ellipticite(faisceau):
    """Un HG_21 pur au waist : la recherche d'ellipticité concentre la puissance dans un mode."""
    zbf = rond(faisceau, 0.0)
    X, Y = np.meshgrid(zbf.x, zbf.y)
    zbf._Ex = hermite_gauss(X, Y, 2, 1, w=W0X).astype(complex)
    fit = zbf.fitInceGaussian(maxOrder=4)
    assert fit.powerFraction > 0.999
    assert fit.waist == pytest.approx(W0X, rel=1e-2)
    assert fit.concentration > 0.95
    assert fit.ellipticity > 10.0


def test_fit_laguerre_gauss_trouve_la_petite_ellipticite(faisceau):
    """LG_{1,2} pair au waist : petite ellipticité."""
    zbf = rond(faisceau, 0.0)
    X, Y = np.meshgrid(zbf.x, zbf.y)
    zbf._Ex = laguerre_gauss(X, Y, 1, 2, "e", w=W0X).astype(complex)
    fit = zbf.fitInceGaussian(maxOrder=4)
    assert fit.powerFraction > 0.999
    assert fit.concentration > 0.95
    assert fit.ellipticity < 0.1


def test_fit_retrouve_le_waist_malgre_un_pilote_faux(faisceau):
    """Le pilote n'est qu'un point de départ : w et R sont ajustés."""
    z = 0.5 * rayleigh(W0X)
    zbf = rond(faisceau, z, wx=1.3 * W0X, wy=1.3 * W0X, zRx=rayleigh(1.3 * W0X), zRy=rayleigh(1.3 * W0X))
    fit = zbf.fitInceGaussian(maxOrder=2)
    assert fit.powerFraction > 0.999
    assert fit.waist == pytest.approx(W0X * np.sqrt(1 + (z / rayleigh(W0X)) ** 2), rel=1e-2)


def test_fit_refus(faisceau, fabrique):
    with pytest.raises(ValueError):
        faisceau(0.0, pilote=False).fitInceGaussian()
    with pytest.raises(ValueError):
        rond(faisceau, 0.0).fitInceGaussian(ellipticity=0.0)
    with pytest.raises(ValueError):
        fabrique(np.zeros((32, 32)), zx=0.0, zRx=1.0, wx=0.1, zRy=1.0, wy=0.1).fitInceGaussian()
