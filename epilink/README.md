# EpiLink : Reticulum sur MeshCore, chiffré en post-quantique, en une seule interface

**Statut : interface radio de Reticulum, à la place d'afit21
et de PQTunnelInterface.**
- Testée hors radio : la vraie interface tourne sur de fausses cartes MeshCore, avec des pertes simulées
  (`test_epilink.py`).
- Pas encore essayée sur l'air.

## En bref

`EpiLinkInterface` remplace afit21 et PQTunnelInterface par **une seule interface Reticulum**, configurée dans **un
seul bloc** de la config. Elle :
- parle directement à la carte companion MeshCore (série, ou TCP par coresplitter) ;
- chiffre chaque paquet Reticulum dans une **session X25519 + ML-KEM-768 propre à chaque paire de nœuds**, avec le
  cœur de PQTunnel (`../pqtunnel/pqtunnel.py`, inchangé : HELLO signé par la carte, poignée de main, anti-rejeu,
  renouvellement) ;
- est conçue pour **le moins de temps d'antenne possible**.

```
Reticulum (NomadNet, LXMF, lxmd…)
   │ paquets RNS (500 octets au plus)
EpiLinkInterface        routes apprises → session PQ du destinataire → fragments → duty cycle
   │ trames brutes binaires (CMD_SEND_RAW_DATA), chiffrées
carte companion → répéteurs MeshCore → carte du destinataire
```

Rien ne part en clair, sauf le HELLO : il est public et signé par la carte.

## Ce qui réduit le temps d'antenne

| Choix | Effet |
|---|---|
| **Trames brutes binaires** (`send_raw_data`) quand le chemin MeshCore est connu | pas d'encodage texte (+25 % avec Z85), pas de bourrage AES du firmware, pas d'accusé de réception radio pour chaque trame |
| **Accusé négatif ciblé** | rien ne revient quand tout arrive. S'il manque un fragment, le destinataire envoie une trame de 29 octets qui liste les manquants, et seuls ceux-là sont renvoyés (3 demandes au plus) |
| **En-tête de 3 octets** : n° de paquet, n° de fragment et total sur un octet | surcoût de 28 octets par trame, session PQ comprise (9 d'en-tête de session et 16 d'authentification, incompressibles) |
| **Unicast par routes apprises** : destinations annoncées, identifiants de lien, preuves, nœud de transport | un paquet ne part qu'une fois, vers le seul nœud concerné. Seuls les annonces, les demandes de chemin et les destinations inconnues partent vers chaque nœud |
| **Poignées de main en binaire direct** quand le chemin est connu | 16 trames au lieu de 24 sur le canal texte |
| **Chemin inconnu** : demande de chemin au firmware (`send_path_discovery`) | petite requête inondée, à laquelle la carte du pair répond sans rien afficher. Le paquet attend la réponse (30 s au plus) puis part en brut. Au plus une demande par minute et par pair, et une dès le HELLO d'un pair dont le chemin manque |
| **Chemin devenu faux** (répéteur déplacé ou éteint) repéré sans émission en plus | si un pair se tait 3 min alors qu'on lui envoie des paquets qui appellent une réponse (données, demandes de lien), ou si 3 accusés négatifs restent sans effet, le chemin est oublié (chez nous et dans le firmware, par la liaison série) puis redemandé. Au plus une fois toutes les 5 min par pair |
| **Duty cycle** calculé sur le temps d'antenne réel (formule LoRa, paramètres radio lus sur la carte) | 10 % par heure glissante par défaut (sous-bande 869,4-869,65 MHz). Au-delà, les paquets attendent ; au-delà de 64 en attente, les plus anciens sont jetés et Reticulum les renvoie |

Ordres de grandeur (SF8, 62,5 kHz, CR 4/8, le préréglage EU étroit de MeshCore), estimés avec la même formule que
l'interface :

| | EpiLink | afit21 + PQTunnel en texte |
|---|---|---|
| Poignée de main ML-KEM (INIT + RESP) | ~25 s (16 trames) | ~36 s (24 trames) |
| Paquet Reticulum de 500 octets, chemin connu | ~5,7 s (4 trames) | ~10 s (6 trames, plus les accusés de réception) |

**À mesurer sur l'air.** afit21 savait aussi envoyer en brut. Le gain principal d'EpiLink vient de l'accusé négatif (au lieu
d'un accusé par trame), du routage unicast, des poignées de main en binaire et de la suppression de la couche texte.

## Différences avec afit21 + PQTunnel

- **Une interface, un bloc de config** au lieu de deux interfaces imbriquées. Le code ne dépend plus des
  fonctions internes d'afit21.
- **Plus de limite à 3 pairs** : la découverte ne dépend plus du mode petit maillage d'afit21. Les annonces vont
  chiffrées vers chaque membre, et leur coût croît avec le nombre de nœuds (une copie par membre).
- **Pas de trames bind** : les membres sont connus par `pq_peers` et par les contacts de la carte.
- **Fiabilité par accusé négatif ciblé**, au lieu des rapports de complétion d'afit21.
  - Quand un paquet découpé reste incomplet plus longtemps qu'il ne faut pour l'émettre (temps d'antenne × fragments
    × sauts, avec de la marge), le destinataire envoie dans sa session la liste des fragments manquants :
    `[K_NACK][n° de paquet][2 octets, bit i = fragment i]`.
  - L'émetteur garde 2 minutes les fragments des paquets découpés, et renvoie seulement ceux-là, rechiffrés avec un
    nouveau compteur. Il fait au plus 3 demandes par paquet, puis abandonne : Reticulum renverra le paquet.
  - Un fragment qui arrive après la reconstitution du paquet est ignoré, sans nouvelle demande.
  - Les paquets d'une seule trame (annonces, petits messages) n'en ont pas besoin : Reticulum les confirme par ses
    preuves.
- **Ce qu'EpiLink ne refait pas** : le fragment de parité et l'estimation des chemins à partir du journal radio.
  La parité serait à ajouter si l'essai sur l'air montre des pertes fréquentes sur plusieurs sauts.

Sur la radio de test, avec 20 % de pertes au hasard (fragments, accusés et renvois compris), sur 40 paquets de 500
octets : 36 à 40 paquets livrés selon le tirage, pour environ 6 trames par paquet. Sans accusé, seuls 41 % passeraient
du premier coup, et chaque échec coûterait un renvoi complet par Reticulum : environ 10 trames par paquet livré, plus
ses délais.

## Installation

La procédure est la même sur chaque nœud, Pi compris.

Prérequis :
- `cryptography` avec ML-KEM (testé avec 50.0.2) ;
- `meshcore` avec `send_raw_data` (testé avec 2.3.17) ;
- coresplitter (installé par reticore) si la carte est partagée avec meshcore-open ou la supervision.

`install.sh` vérifie les deux. afit21 n'est plus nécessaire.

**Tous les nœuds Reticulum de l'équipe passent à EpiLink ensemble** : un nœud resté sur afit21 ne les comprend pas.

### 1. Installer

```bash
cd EpiMesh/epilink && ./install.sh                     # PC (config ~/.reticulum, Python de reticore)
```

Sur un PC, la carte est partagée par **coresplitter** (installé avec reticore) entre meshcore-open, rnsd et
l'observateur MQTT. EpiLink s'y connecte en TCP, comme le faisait afit21.

Sur le Pi, `./pi/deploy.sh` copie déjà `EpiLinkInterface.py` et `pqtunnel.py`, et crée la clé. Pour le faire à la
main :

```bash
sudo -u reticulum ./install.sh --config /var/lib/reticulum/.reticulum --python /opt/rns-venv/bin/python
```

La clé de tunnel est la même que celle de PQTunnel (`pqtunnel.key`) : un nœud qui avait PQTunnel la garde.

### 2. Configurer : un seul bloc

Retirer (ou désactiver) les blocs `[[Smart MeshCore Interface]]` et `[[PQ Tunnel]]`, puis :

```ini
  [[EpiMesh LoRa]]
    type = EpiLinkInterface
    interface_enabled = yes
    transport = tcp                    # par coresplitter ; ou serial (port, baudrate) si rnsd a la carte à lui seul
    host = 127.0.0.1
    tcp_port = 5001                    # port de coresplitter réservé à rnsd
    pq_key = ~/.reticulum/pqtunnel.key # Pi : /var/lib/reticulum/.reticulum/pqtunnel.key
    pq_peers = e956e19f3b05dbe1, a24d5643cde40b3b   # cartes de tous les AUTRES nœuds, Pi compris
    duty_cycle = 0.08                  # plafond de l'équipe (radio partagée), comme avec afit21
    ingress_control = yes
    announce_rate_target = 600
    # Réglages facultatifs (valeurs par défaut) :
    # link_mode = raw                  # text si un répéteur ne relaie pas les trames brutes
    # duty_cycle = 0.1                 # fraction du temps d'antenne, par heure glissante
    # channel_idx = 35                 # canal de la carte réservé aux HELLO (écrasé au démarrage)
    # channel_name = EpiLink
    # channel_secret = …               # 32 caractères hex ; par défaut, un secret fixe propre à EpiLink
    # bitrate = 80                     # débit annoncé à Reticulum (délais de ses liens)
    # pq_hello_interval = 300          # s, HELLO tant qu'une session manque
    # pq_rekey_interval = 86400        # s, renouvellement des sessions (l'allonger réduit le temps d'antenne)
    # pq_handshake_retry = 120         # s, premier délai de relance (doublé jusqu'à 15 min)
    # pq_fragment_spacing = 3          # s, entre deux fragments d'une poignée de main (tirée au hasard entre 0,5 et 1,5 fois)
    # record_clear = …                 # fichier : clair des trames que CE nœud déchiffre (désassembleur, vue déchiffrée)
    # record_clear_days = 7            # durée de conservation de ce clair
```

`record_clear` est désactivé par défaut. Il garde, pour chaque trame que ce nœud déchiffre, son clair (en-tête EpiLink
et paquet Reticulum, dont le contenu reste chiffré de bout en bout par Reticulum), indexé par les 16 premiers octets du
SHA-256 de la trame. Le désassembleur de la supervision retrouve ainsi le clair d'une trame entendue sans qu'aucune clé
de session ne sorte d'EpiLink. Ce fichier (600) révèle ce qu'EpiLink cache à l'écoute (destinations, annonces) : il
n'est activé que sur le Pi.

### Remplir `pq_peers`

`pq_peers` liste les cartes avec qui ce nœud ouvre une session. Il se remplit avec `reticore peers`, sans recopier de
clé : l'outil lit les contacts de la carte (cache de coresplitter) et les **candidates**, ces cartes qu'EpiLink a vues
envoyer des HELLO signés sans être autorisées. Rien n'est jamais autorisé tout seul : une carte à portée radio
pourrait sinon s'inviter (menace S-7, mesure G-K8).

```bash
reticore peers                     # notre carte (clé et empreinte à donner), les autorisées, les candidates
reticore peers --contacts          # en plus : les contacts companion de la carte
reticore peers add n4-demo n2     # autoriser par morceau de nom de contact (ou début de clé, ≥ 16 hex)
reticore peers remove c2           # retirer
```

Puis redémarrer rnsd. Chaque nœud autorise tous les autres, dans les deux sens. Avant d'autoriser une candidate,
comparer de vive voix l'empreinte affichée avec celle que son propriétaire lit dans son propre `reticore peers`.
L'outil existe aussi seul : `epilink_peers.py`, installé à côté d'EpiLink (`--config`, `--cache`, `--help`).

Sur le Pi, ce bloc est le seul bloc radio de `pi/reticulum.config`, que `pi/deploy.sh` reprend à chaque déploiement
(le reste de la config en place est gardé, la différence affichée avant d'appliquer ; `--force` pour tout remplacer) :
remplir `pq_peers` dans le dépôt, depuis un PC, avec les contacts de sa carte :

```bash
~/.local/share/reticore/venv/bin/python epilink/epilink_peers.py add n1-demo n2-demo --config pi/reticulum.config
```

`reticore peers --service` sur le Pi montre les candidates vues par le Pi ; un `add --service` y serait effacé par
le prochain `deploy.sh`. Ensuite, lancer
`./pi/deploy.sh`.

Le canal `channel_idx` de la carte est réécrit au démarrage : choisir un numéro que les applications MeshCore
n'utilisent pas. Par défaut, c'est celui d'afit21 (n°35) : le canal `EPITA-RNS` y est remplacé par « EpiLink ».
Ce canal ne porte que les HELLO, publics et signés : le secret par défaut suffit, il n'y a rien à distribuer.

### Avec reticore

Le dépôt contient une version de reticore adaptée à EpiLink (`reticore/reticore`, 0.4.2-epilink).
`epilink/install.sh` l'installe à la place du script d'origine, gardé dans `reticore.orig-0.4.2`. Elle :
- écrit le bloc `[[EpiMesh LoRa]]` (type `EpiLinkInterface`) au lieu du bloc afit21, et désactive tout bloc afit21
  restant ;
- règle le transport : `serial` en mode `reticulum`, `tcp` vers coresplitter (127.0.0.1:5001) en mode `all` et en
  `service install` ;
- plafonne le temps d'antenne à 8 % (variables `RETICORE_DUTY_SOLO` et `RETICORE_DUTY_SHARED` pour changer) ;
- ne remplit jamais `pq_peers` tout seul (avertissement s'il est vide) ; `reticore peers` le gère (voir plus haut) ;
- donne à une seconde instance (`--name`) sa propre clé post-quantique ;
- applique `reticore channel join | leave | status` au canal des HELLO d'EpiLink.

```bash
reticore all --observe            # coresplitter + meshcore-open + rnsd avec EpiLink + observateur + NomadNet
reticore status                   # « EpiLink online: carte … » au lancement
```

Canal privé : il doit être **le même sur tous les nœuds**, Pi compris (`reticore channel join --service` sur le Pi),
sinon les HELLO ne passent plus et aucune session ne s'ouvre. Par défaut, tous les nœuds utilisent le canal
« EpiLink » avec le secret propre à EpiLink, ce qui suffit : les HELLO sont publics et signés.

Sur le Pi, `reticore service install --port … --observe` écrit lui aussi le bloc EpiLink. Il prévient si
`EpiLinkInterface.py`, `pqtunnel.py` ou la clé manquent : `pi/deploy.sh` les installe.

### 3. Vérifier

Dans le logfile de Reticulum :

```
… EpiLinkInterface[EpiMesh LoRa]: post-quantique, empreinte 09da-…, 2 pair(s) autorisé(s), mode raw
… en ligne, carte 4dd7cb639c2cc483…, radio SF8 BW62.5 CR4/8, duty cycle 10%
… HELLO signé par notre carte MeshCore 4dd7cb639c2cc483…
… nœud e956e19f3b05dbe1… (empreinte 7eff-…, il initie)
… session établie avec e956e19f3b05dbe1… (répondeur)
```

Ajouter et retirer un nœud, sauvegarde, dépannage des signatures : comme PQTunnel (`../pqtunnel/README.md`).

## Corrections d'audit

Audit interne ; les attaques étudiées sont rejouées par les tests.

| Point | Correction |
|---|---|
| E1 rejeu de HELLO | HELLO daté : numéro de démarrage de 8 octets, signé, toujours croissant (gardé dans `pqtunnel.key.state`) ; un HELLO plus ancien que le dernier accepté est refusé |
| E2, E9 réassemblage | chaque fragment porte l'empreinte du message (4 octets de SHA-256) : regroupement par (empreinte, total), premier fragment gardé pour chaque n°, message vérifié à la fin |
| E3 canal des HELLO | le canal de la carte est lu avant d'être réécrit (avertissement s'il servait à autre chose) ; avertissement tant que le secret public par défaut est utilisé |
| E5 `deploy.sh` | fusion au lieu d'écraser : seul le bloc EpiLink vient du dépôt (`pi/merge-config.py`) |
| E6 notre carte dans `pq_peers` | écartée au démarrage, avec avertissement |
| E7 session à sens unique | le répondeur n'émet qu'une fois la session confirmée par le pair |
| E8 RESP rejoué | un INIT en double n'obtient le même RESP qu'une fois par minute, 5 fois au plus |
| E10 redémarrage d'un pair | l'INIT en attente est abandonné quand le HELLO annonce un redémarrage : plus de blocage de 30 min |
| R1 poignée de main incomplète | accusé négatif (`T_HNACK`) : seuls les fragments perdus d'un INIT ou d'un RESP sont renvoyés (3 demandes au plus) |
| Inondations (jusqu'à 16 % de temps d'antenne mesurés sur l'air) | une poignée de main ne part jamais sur le canal (que tous les répéteurs du voisinage réémettent) : sans chemin connu, elle attend la réponse à une demande de chemin (2 min au plus), puis part en direct. HELLO périodiques de plus en plus espacés tant qu'un pair manque (5, 10, 20, puis 30 min), retour à 5 min dès qu'un nœud apparaît ou qu'une session s'ouvre |
| Route texte | un voisin direct et tout chemin connu passent en trames brutes, quelle que soit la taille des empreintes de saut (octet `path_len` codé comme le firmware l'attend) ; une poignée de main vers un pair ne passe jamais sur le canal |

Les délais du protocole (réutilisation d'un INIT, RESP en double, âge des sessions) suivent l'horloge de l'interface.

**Changement de format** : HELLO (type 7, 137 octets) et fragments (type 8, en-tête de 7 octets) ne sont pas compris par
l'ancienne version, qui les ignore. **Tous les nœuds passent à cette version ensemble** (Pi compris). Les clés, les
empreintes et `pq_peers` ne changent pas.

## Tests

```bash
~/.local/share/reticore/venv/bin/python epilink/test_epilink.py
~/.local/share/reticore/venv/bin/python epilink/test_peers.py      # reticore peers / epilink_peers.py
```

Le test fait tourner la vraie interface sur de fausses cartes MeshCore, reliées par une radio simulée où **chaque
trame brute est entendue de tous**. Il vérifie :
- la formule du temps d'antenne (référence Semtech) et la fenêtre du duty cycle ;
- les sessions entre tous les membres, l'intrus hors de `pq_peers` exclu (et noté comme candidat, fichier en 600), et
  les poignées de main en binaire direct ;
- les annonces : chiffrées, reçues par chaque membre, jamais par l'intrus, aucun en-tête Reticulum lisible sur l'air ;
- l'unicast : une seule trame part, illisible pour le Pi et l'intrus qui l'entendent ;
- un paquet de 500 octets en 4 trames brutes, reconstitué à l'identique ;
- les destinations inconnues (vers chaque membre), le transport par le Pi (HEADER_2), une route directe que l'annonce
  relayée n'écrase pas ;
- les liens (identifiant calculé par Reticulum) et les preuves, renvoyés au bon nœud ;
- un chemin inconnu : une demande de chemin, puis des trames brutes, sans aucun message texte ;
- une demande de chemin perdue : le paquet attend 30 s au plus, puis une nouvelle demande part plus tard ;
- `link_mode = text` : messages directs texte, chiffrés ;
- les chemins devenus faux :
  - un pair qui répond garde son chemin, sans aucune émission en plus ;
  - un pair silencieux depuis 3 min : chemin oublié (firmware compris), redemandé, trafic repris ;
  - un pair éteint : remises en cause espacées de 5 min ;
  - 3 accusés négatifs sans effet : le destinataire redemande son chemin vers l'émetteur ;
- le redémarrage d'un nœud, avec les sessions refaites.
- les pertes simulées :
  - sans perte, aucun accusé ;
  - un fragment perdu, au milieu ou à la fin : un accusé et un seul renvoi ;
  - l'accusé lui-même perdu : une nouvelle demande ;
  - une perte persistante : 3 demandes, puis abandon, sans boucle ;
  - un fragment en double après coup : ignoré ;
  - 20 % de pertes au hasard : au moins 85 % de paquets livrés.

**Non testé** :
- l'essai sur l'air : relais des trames brutes par le rooftop, pertes, temps d'antenne réel ;
- la commande `SIGN` d'une vraie carte ;
- la connexion série ou TCP réelle et la reconnexion ;
- les liens Reticulum longs (NomadNet) sur un lien dégradé, et le réglage des délais de l'accusé négatif sur l'air.

## Limites connues

- Chemins à empreintes de saut de 2 ou 3 octets (notre réseau : 2) : en trames brutes, EpiLink codant
  lui-même l'octet `path_len` de `CMD_SEND_RAW_DATA` (la bibliothèque meshcore n'y met que la longueur du chemin).
  Validé sur l'air : d'un nœud à l'autre par un répéteur (1 saut, `path_len` 0x41), trame relayée (vue en 0x40 par
  les observateurs), message LXMF livré.
- Une copie de chaque annonce par membre : le coût croît avec la taille de l'équipe, comme les poignées de main
  (n(n-1)/2 par jour).
- Un répéteur qui ne relaierait pas les trames brutes coupe le lien sans prévenir : passer alors en `link_mode = text`.
- **Chemins longs** : MeshCore les gère (jusqu'à 64 sauts), et EpiLink adapte la taille des trames et ses délais au
  nombre de sauts. En revanche, Reticulum ne voit qu'un saut à travers cette interface, quel que soit le nombre de sauts
  MeshCore. Ses délais de lien dépendent du `bitrate` annoncé (80 : environ 56 s pour établir un lien). Sur des chemins
  de plus d'une dizaine de sauts, avec le duty cycle, baisser `bitrate` pour allonger ces délais.
- **Ce qu'on voit dans meshcore-open** :
  - rien dans les conversations directes (trames brutes et demandes de chemin ne s'y affichent pas, sauf en
    `link_mode = text`) ;
  - dans le canal « EpiLink », de temps en temps, des messages illisibles commençant par `~` : les HELLO, et les
    poignées de main tant que le chemin vers le pair n'est pas connu. Ce canal (`channel_idx`) est réservé.
- Un chemin devenu faux n'est repéré qu'après un délai : 3 min de silence d'un pair à qui l'on envoie des paquets
  qui appellent une réponse, ou 3 accusés négatifs sans effet. Entre-temps, les trames vers ce pair se perdent.
- Protocole écrit par l'équipe, audité en interne, **sans revue externe** (primitives normalisées, comme PQTunnel).
