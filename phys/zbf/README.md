# zbf

Lire, écrire et manipuler les **Zemax Beam Files** (`.zbf`) : la coupe transverse du champ électrique d'un faisceau, telle que l'exporte la propagation optique physique (POP) d'OpticStudio.

- lecture et écriture du format binaire, polarisé ou non, en mm, cm, pouces ou m ;
- puissance, irradiance, phase, vecteur de Poynting ;
- faisceau pilote ajusté en champ lointain (`setPilotBeam`), inversion du sens de propagation ;
- rééchantillonnage vers une fenêtre adaptée à POP (`resampleWindow`) ;
- décomposition en modes d'Ince-Gauss (`fitInceGaussian`).

## Installer

Depuis un autre projet géré par uv :

    uv add "zbf @ git+https://github.com/MaximeTousignant/miluRepo#subdirectory=phys/zbf"

Avec l'affichage (`ZBF.display`, qui demande matplotlib) :

    uv add "zbf[plot] @ git+https://github.com/MaximeTousignant/miluRepo#subdirectory=phys/zbf"

Pour figer une version précise, ajouter `@<commit>` après `miluRepo`. Avec pip, la même URL fonctionne (`pip install "zbf @ git+…"`).

Python ≥ 3.10, numpy ≥ 2.0, scipy ≥ 1.10.

## Utiliser

```python
from zbf import ZBF

zbf = ZBF("faisceau.zbf")
print(zbf)                        # résumé : échantillonnage, puissance, polarisation, pilote
zbf.setTotalPower(1.0)            # W
zbf.setPilotBeam(zposition_mm=0.0)
zbf.resampleWindow(512)
fit = zbf.fitInceGaussian(maxOrder=6)
print(fit)
zbf.writeBeamFile("faisceau_512.zbf")
```

Les grandeurs par axe suivent l'ordre de numpy : `zbf.shape == (ny, nx)`, `zbf.spacing == (dy, dx)`, `zbf.waist == (wy, wx)`. Les longueurs sont rendues en mm quelle que soit l'unité du fichier.

## Tester

Depuis la racine de miluRepo, qui déclare ce paquet comme membre de son workspace uv :

    uv run pytest phys/zbf

Les tests n'utilisent aucun fichier Zemax réel : ils écrivent des fichiers ZBF synthétiques (faisceaux gaussiens, Hermite-Gauss, Laguerre-Gauss) avec un écrivain indépendant de la classe. Ils garantissent donc la cohérence interne du paquet et le respect du format, mais **pas** les conventions de Zemax qu'aucune spécification publique ne fixe (signe de la phase, largeur = (n − 1)·dx).

## Licence

CC0 1.0 — domaine public. Voir `LICENSE`.
