# epidissect : désassembleur de trames sur votre machine

À la Wireshark, pour notre réseau : chaque trame que capte une carte companion MeshCore est décodée couche par couche
(radio LoRa, MeshCore, EpiLink, Reticulum), avec ses octets en hexadécimal et en ASCII. Même décodeur que la page
Trafic de la supervision (`pc/supervision/dissect.py`), même panneau (`pc/supervision/web/dissector.js`).

**Il ne fait qu'écouter** le journal de réception de la carte (trames 0x88) : rien n'est jamais émis.

## Installation

```bash
epidissect/install.sh     # avec le Python de reticore ; ajoute aussi « reticore dissect »
```

À relancer après une mise à jour de reticore : le mode `dissect` est greffé sur le script reticore installé
(`patch_reticore.py`, sans rien changer d'autre ; copie gardée en `reticore.before-epidissect`).

## Lancer

| Commande | Ce qui se passe |
|---|---|
| `reticore dissect` | reticore sert de passerelle : coresplitter démarre s'il ne tourne pas (arrêté en sortant), epidissect se branche sur son port MeshCore. La carte reste partagée avec meshcore-open, rnsd, l'observateur. |
| `reticore dissect --port /dev/serial/by-path/… -- --text -V` | même chose sur une carte précise ; après `--`, les options d'epidissect |
| `epidissect` | se branche sur le coresplitter déjà lancé par reticore (`127.0.0.1:5000`) |
| `epidissect --port /dev/ttyUSB0` | ouvre la carte branchée en USB pour lui seul (reticore arrêté) |
| `epidissect --read capture.jsonl` | relit une capture |

Affichage :
- par défaut, une page dans le navigateur (`http://127.0.0.1:8770`, jamais ouverte au réseau) : tableau des trames en
  direct à gauche, désassembleur à droite, séparateur déplaçable. Survoler un champ surligne ses octets, et
  inversement. Filtres par type et filtre texte à la volée. Bouton « Enregistrer » : la capture en JSON (une trame par ligne) ;
- `--text` : une ligne par trame dans le terminal, comme tshark ; `-V` ajoute l'arbre complet de chaque trame.

Options : `--filter "advert 5c"` (tous les mots doivent apparaître : type, routage, empreintes, octets hexa),
`--write capture.jsonl` (fichier en 600 : ce sont des métadonnées de trafic), `--http PORT`, `--no-browser`.

## Vue déchiffrée

`--clear FICHIER` lit le clair qu'EpiLink enregistre sur ce nœud (`record_clear`, voir `epilink/README.md`). Seules
les trames que ce nœud a lui-même déchiffrées apparaissent en clair (en-tête EpiLink, en-tête Reticulum) ; les
autres restent chiffrées, c'est voulu. Sans `--clear`, seule la vue de l'écoute existe : ce qu'une antenne quelconque
capte.

## Sécurité

- L'interface n'écoute que sur 127.0.0.1 et refuse tout autre nom d'hôte (pas de « DNS rebinding » depuis un site web).
- coresplitter n'a pas d'authentification : `--tcp` vers une autre machine seulement par un tunnel SSH ou WireGuard.

Tests : `python3 -m unittest test_epidissect` (dans ce dossier).
