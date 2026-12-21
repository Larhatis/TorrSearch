# Plan — chantier 17 (retrait de l'ancienne VOSTFR)

1. `TransmissionClient` : champ `doneDate` → `TorrentInfo.done_date` (test de contrat sur un vrai
   `transmission_rpc.Torrent`, 0 ⇒ `None`).
2. `GrabRegistry.all()`.
3. `monitor/retire.py` : `retire_replaced_copies` — tests : film (cible), film sans cible (titre),
   VF pas finie / finie depuis < 2 h / sans `doneDate` / en erreur, VOSTFR manuelle, VF manuelle,
   VF plus ancienne, même nom, série couverte / partiellement couverte, plafond, surveillance
   coupée, échec de `remove`.
4. Branchement dans `MonitorRunner` après la purge ; version 0.17.0, AGENTS.md.
