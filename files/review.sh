#!/bin/bash
# Run one Ultrareview and keep what it prints. Usage: review.sh <record> <folder> <claude>
base=$1 folder=$2 claude=$3
cd "$folder" || { echo 1 > "$base.status"; exit 1; }
"$claude" ultrareview 2>&1 | tee "$base.log"
echo "${PIPESTATUS[0]}" > "$base.status"
cd /  # waiting below must not keep the project "in use"
echo
echo "Saved to $base.log"
read -r -p "Press Enter to close."
