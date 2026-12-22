#!/usr/bin/env bash
# e1c seed-pair RESUME runner after 2026-12-22 reboot (pre-registered resume rule):
# s12346 U (--continue, resume 1/2) -> s12347 W -> s12347 U, strictly serial; any arm exit!=0 stops the rest.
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
run_arm() { # $1=seed $2=arm $3=manifest [$4=--continue]
  local seed=$1 arm=$2 man=$3 extra=${4:-}
  local cmd=(scripts/run_nnunet_stage2b.py train --arm "$arm" --seed "$seed" --weight-manifest "$man"
             --results-root "$RR/s$seed/$arm" --config "config/e1c_seedpair_$seed.yaml" ${extra:+"$extra"})
  log "ARM s$seed-$arm START: $PY ${cmd[*]}"
  stdbuf -oL -eL "$PY" -u "${cmd[@]}" > >(tsp >> "logs/seedpairs-s$seed-$arm.log") \
    2> >(tsp >> "logs/seedpairs-s$seed-$arm.err.log")
  local rc=$?
  log "ARM s$seed-$arm END exit=$rc"
  return $rc
}
log "resume runner START pid=$$ host=$(hostname)"
log "config sha256 s12346: $(sha256sum config/e1c_seedpair_12346.yaml | cut -d' ' -f1)"
log "config sha256 s12347: $(sha256sum config/e1c_seedpair_12347.yaml | cut -d' ' -f1)"
log "git HEAD: $(git rev-parse HEAD)"
log "resume count: s12346-u resume 1/2 (pre-registered max 2 per arm); s12346-w already final, not rerun"
for spec in "12346 u $UM --continue" "12347 w $WM" "12347 u $UM"; do
  # shellcheck disable=SC2086
  run_arm $spec; rc=$?
  if [ "$rc" -ne 0 ]; then log "ARM [$spec] FAILED exit=$rc -> remaining arms NOT STARTED"; exit "$rc"; fi
done
log "resume runner DONE all 3 arms exit=0"
