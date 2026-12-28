"""
Outillage commun aux tests de ZBF.py.

Les fichiers ZBF de test sont écrits par `ecrire_zbf`, un écrivain indépendant de la classe ZBF : il suit la
spécification binaire champ par champ avec `struct`, sans passer par le dtype '<c16' qu'utilise la classe.
Ainsi, la lecture de ZBF est confrontée à une source qui ne partage pas son code.

Convention de phase supposée par ZBF.py (et donc vérifiée ici pour sa cohérence interne, pas contre Zemax) :
  - dans le repère plat, un faisceau gaussien porte exp(-j k r² / (2 R(z))) ;
  - hors de la zone de Rayleigh (|z| > zR), Zemax référence la phase à la sphère pilote : le champ stocké est
    le champ plat multiplié par exp(+j k r² / (2 R(z))), axe par axe.
"""

import sys
from pathlib import Path
from struct import pack

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Un faisceau de référence : 1 µm, waists distincts en x et en y pour démasquer toute inversion d'axes.
LAM = 1.0e-3  # mm, dans le milieu
W0X = 0.10  # mm
W0Y = 0.07  # mm
N = 256
DX = 0.012  # mm
DY = 0.011  # mm, distinct de DX pour la même raison

TAILLE_ENTETE = 5 * 4 + 4 * 4 + 12 * 8 + 8 * 8  # 196 octets


def rayleigh(w0, lam=LAM):
    return np.pi * w0 ** 2 / lam


def axes(nx, ny, dx, dy):
    """Positions des échantillons, (0, 0) à l'indice (ny/2, nx/2)."""
    return (np.arange(nx) - nx // 2) * dx, (np.arange(ny) - ny // 2) * dy


def gaussien1d(a, w0, z, lam=LAM, stocke=True):
    """
    Facteur 1D d'un faisceau gaussien à la distance z de son waist, puissance indépendante de z, sans Gouy.
    stocke=True : référence de phase Zemax (sphère pilote hors de la zone de Rayleigh).
    """
    zR = rayleigh(w0, lam)
    w = w0 * np.sqrt(1.0 + (z / zR) ** 2)
    k = 2.0 * np.pi / lam
    invR = z / (z ** 2 + zR ** 2)
    champ = np.sqrt(w0 / w) * np.exp(-np.square(a) / w ** 2) * np.exp(-1j * 0.5 * k * invR * np.square(a))
    if stocke and abs(z) > zR:
        champ = champ * np.exp(+1j * 0.5 * k * invR * np.square(a))
    return champ


def gaussien(nx, ny, dx, dy, w0x, w0y, z, lam=LAM, stocke=True):
    x, y = axes(nx, ny, dx, dy)
    return np.outer(gaussien1d(y, w0y, z, lam, stocke), gaussien1d(x, w0x, z, lam, stocke))


def ecrire_zbf(chemin, Ex, Ey=None, *, units=0, dx=DX, dy=DY, zx=0.0, zRx=0.0, wx=0.0, zy=0.0, zRy=0.0, wy=0.0,
               lam=LAM, index=1.0, recepteur=0.0, systeme=0.0, version=1, inutilises=(0, 0, 0, 0)):
    """Écrit un fichier ZBF selon la spécification binaire, sans rien emprunter à ZBF.py."""
    Ex = np.asarray(Ex, dtype=complex)
    ny, nx = Ex.shape

    def donnees(E):
        E = np.asarray(E, dtype=complex)
        out = bytearray()
        for j in range(ny):  # ligne par ligne, x le plus rapide ; (réel, imaginaire) par point
            for i in range(nx):
                out += pack("<dd", E[j, i].real, E[j, i].imag)
        return bytes(out)

    with open(chemin, "wb") as f:
        f.write(pack("<5i", version, nx, ny, int(Ey is not None), units))
        f.write(pack("<4i", *inutilises))
        f.write(pack("<12d", dx, dy, zx, zRx, wx, zy, zRy, wy, lam, index, recepteur, systeme))
        f.write(pack("<8d", *([0.0] * 8)))
        f.write(donnees(Ex))
        if Ey is not None:
            f.write(donnees(Ey))
    return Path(chemin)


@pytest.fixture
def fabrique(tmp_path):
    """fabrique(Ex, Ey=None, nom=..., **entete) -> ZBF lu depuis un fichier écrit par ecrire_zbf."""
    from ZBF import ZBF

    compteur = iter(range(10 ** 6))

    def _fabrique(Ex, Ey=None, nom=None, **entete):
        chemin = tmp_path / (nom or f"test{next(compteur)}.zbf")
        ecrire_zbf(chemin, Ex, Ey, **entete)
        return ZBF(chemin)

    return _fabrique


@pytest.fixture
def faisceau(fabrique):
    """faisceau(z, pilote=True, ...) -> ZBF d'un gaussien astigmatique (W0X, W0Y) à la distance z du waist."""

    def _faisceau(z, pilote=True, w0x=W0X, w0y=W0Y, nx=N, ny=N, dx=DX, dy=DY, Ey=None, **entete):
        # Sans pilote dans l'en-tête, rien ne référence la phase à une sphère : elle est plate.
        Ex = gaussien(nx, ny, dx, dy, w0x, w0y, z, stocke=pilote)
        if pilote:
            entete = dict(zx=z, zRx=rayleigh(w0x), wx=w0x, zy=z, zRy=rayleigh(w0y), wy=w0y) | entete
        return fabrique(Ex, Ey, dx=dx, dy=dy, **entete)

    return _faisceau


def erreur_relative(a, b):
    return float(np.linalg.norm(a - b) / np.linalg.norm(b))
