# v14 - one command to install / update / check / uninstall

* `install.sh` sub-commands (`update`, `status`, `check`, `uninstall`) usable through the same curl one-liner
  (`... | sudo bash -s -- check`). Installed management tool: `awg-panel` (menu + commands).
* Update now also covers AmneziaWG packages (`ops/update-awg.sh`: validate config with the new tools, re-create the tunnel only
  if a new version was installed, automatic rollback) and the Xray binary (version-aware, restart only when newer).
* `VERSION` file; `awg-panel check` compares installed vs repository vs Xray release vs apt candidate.
* Per-user random junk pattern (Jc/Jmin/Jmax) for new client configs (`AWG_RANDOMIZE_JUNK`, default on).
* `ops/upgrade-awg2.sh`: parameter ranges aligned with the AmneziaWG 2.0 docs / community installers.
* `uninstall.sh`: backup of the user database, removes panel + Xray + watchdog + tools, `--yes --purge --no-backup`.
* Tests: `tests/test_cli.sh`, `tests/test_junk.py` (+ all earlier suites incl. real-binary Xray test).
