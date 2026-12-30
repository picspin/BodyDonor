#!/usr/bin/env bash
# e1c seed-pair 1000-epoch training (seeds 12346/12347, pre-registered):
# s12346 W -> s12346 U -> s12347 W -> s12347 U, strictly serial; any arm exit!=0 stops the rest.
# DO NOT RUN without coordinator approval (preparation round only writes this file).
set -u
cd "$HOME/work/BodyDonor-e1c-fulltrain-fix" || exit 99
PY="$HOME/work/BodyDonor/.venv-nnunet/bin/python"
export PYTHONPATH=src:scripts
RR="$HOME/data/BodyDonor/nnUNet_results_e1c_seedpairs"
WM=eval/e1b_weight_manifest_v2.json
UM=eval/e1c_u_weight_manifest.json
mkdir -p logs
log() { echo "[$(date '+%F %T')] $*"; }
tsp() { while IFS= read -r l; do echo "[$(date '+%F %T')] $l"; done; }
run_arm() { # $1=seed $2=arm $3=manifest
  local seed=$1 arm=$2 man=$3
  local cmd=(scripts/run_nnunet_stage2b.py train --arm "$arm" --seed "$seed" --weight-manifest "$man"
             --results-root "$RR/s$seed/$arm" --config "config/e1c_seedpair_$seed.yaml")
  log "ARM s$seed-$arm START: $PY ${cmd[*]}"
  stdbuf -oL -eL "$PY" -u "${cmd[@]}" > >(tsp >> "logs/seedpairs-s$seed-$arm.log") \
    2> >(tsp >> "logs/seedpairs-s$seed-$arm.err.log")
  local rc=$?
  log "ARM s$seed-$arm END exit=$rc"
  return $rc
}
log "runner START pid=$$ host=$(hostname)"
log "config sha256 s12346: $(sha256sum config/e1c_seedpair_12346.yaml | cut -d' ' -f1)"
log "config sha256 s12347: $(sha256sum config/e1c_seedpair_12347.yaml | cut -d' ' -f1)"
log "git HEAD: $(git rev-parse HEAD)"
for spec in "12346 w $WM" "12346 u $UM" "12347 w $WM" "12347 u $UM"; do
  # shellcheck disable=SC2086
  run_arm $spec; rc=$?
  if [ "$rc" -ne 0 ]; then log "ARM [$spec] FAILED exit=$rc -> remaining arms NOT STARTED"; exit "$rc"; fi
done
log "runner DONE all 4 arms exit=0"
