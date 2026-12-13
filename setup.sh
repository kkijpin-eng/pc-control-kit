#!/bin/bash
# Terminal setup. Run from your own account, without sudo:  ./setup.sh
#   ./setup.sh           set up (or update) this computer
#   ./setup.sh page      put the current page on the router
#   ./setup.sh update    what ./update.sh runs after fetching: no questions that have a known answer
#   ./setup.sh remove    stop an extra computer from sending its stats
#   ./setup.sh uninstall what ./uninstall.sh runs: take pc-control off this computer
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=$HERE/files
CONF=${PC_CONTROL_CONF:-/etc/pc-control}      # set only by the tests
PAGE_STAMP=$HOME/.local/state/pc-control/router-page  # router address, and which page it was given
router_program() { python3 -I "$HERE/router/build.py"; }  # with the page inside it
# the page and everything else the router is given: a change to any of it is worth another visit to the router
page_hash() { { router_program; cat "$HERE/router/pc-wake.init" "$HERE/router/pc-wake-update" "$HERE/router/setup-on-router.sh" "$SRC/release-keys.pub"; } | sha256sum | cut -d' ' -f1; }

say() { printf '\n== %s\n' "$*"; }
ask() { local a; read -rp "$1 [y/N] " a; [ "$a" = y ] || [ "$a" = Y ]; }
die() { echo "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || die "Please install $1 first${2:+: $2}"; }

[ "$(id -u)" != 0 ] || die "Run without sudo. You will be asked for it when needed."
need python3

# Shows which Tailscale account is active and makes you confirm it; it is never switched for you.
confirm_tailnet() {
    need tailscale "https://tailscale.com/download/linux"
    tailscale status >/dev/null 2>&1 || die "Sign this computer in first: sudo tailscale up"
    read -r TAILNET LOGIN DNSNAME < <(tailscale status --json | python3 -I -c '
import json, sys
s = json.load(sys.stdin)
me = s["Self"]
print(s["CurrentTailnet"]["Name"].replace(" ", "_"), s["User"][str(me["UserID"])]["LoginName"], me["DNSName"].rstrip("."))')
    echo "Tailnet: $TAILNET    Login: $LOGIN    This computer: $DNSNAME"
    [ "$LOGIN" != "${EXPECT:-}" ] || return 0  # the account this PC was set up with
    ask "Is this the account you want to use?" || die "Switch with 'tailscale switch', then run setup again."
}

# ---------------------------------------------------------------- extra computer
AUX_DIR=$HOME/.local/share/pc-control
UNITS=$HOME/.config/systemd/user

# What an extra computer holds: AUX_DIR has a folder per version (v1.2, v1.3) and `current`, a link to the one in use. report.py
# (below) puts a version in place, and also does that when it updates itself from GitHub. Older setups kept report.py and
# stats.py directly in AUX_DIR; installing a version leaves a link where report.py was and removes stats.py.
aux_install() { python3 -I "$SRC/report.py" install "$SRC" "$(tr -d '\n' < "$HERE/VERSION")"; }

aux_remove() {
    systemctl --user disable --now pc-control-report.timer 2>/dev/null || true
    rm -f "$UNITS"/pc-control-report.{service,timer} "$HOME/.config/pc-control/aux.json"
    rm -rf "$AUX_DIR"/v[0-9]* "$AUX_DIR"/.new-*
    rm -f "$AUX_DIR"/{current,report.py,stats.py,update.json,.lock} "$AUX_DIR"/.link-* "$AUX_DIR"/.state-*
    rmdir "$AUX_DIR" 2>/dev/null || true
    systemctl --user daemon-reload
    echo "Removed. On the main PC:  sudo python3 /opt/pc-control/devices.py remove $(hostname | cut -c1-24)"
}

aux_units() {  # the timer runs report.py every 15 minutes; report.py looks for an update itself, at most once a day
    mkdir -p "$UNITS"
    cat > "$UNITS/pc-control-report.service" <<'UNIT'
[Unit]
Description=Send Claude Code token counts to the main PC, and look for an update

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I %h/.local/share/pc-control/current/report.py
TimeoutStartSec=10min
NoNewPrivileges=yes
UNIT
    cat > "$UNITS/pc-control-report.timer" <<'UNIT'
[Unit]
Description=Send token counts every 15 minutes

[Timer]
OnStartupSec=2min
OnUnitActiveSec=15min

[Install]
WantedBy=timers.target
UNIT
    systemctl --user daemon-reload
}

aux_setup() {
    need systemctl
    confirm_tailnet
    say "Which computer is your main PC?"
    mapfile -t PEERS < <(tailscale status --json | python3 -I -c '
import json, sys
for p in (json.load(sys.stdin).get("Peer") or {}).values():
    if p.get("OS") == "linux" and p.get("Online"):
        print(p["DNSName"].rstrip("."))')
    [ ${#PEERS[@]} -gt 0 ] || die "No other Linux computer is online in this tailnet. Wake your main PC and try again."
    local i
    for i in "${!PEERS[@]}"; do echo "  $((i + 1))) ${PEERS[$i]}"; done
    read -rp "Number: " i
    [[ $i =~ ^[0-9]+$ ]] && [ "$i" -ge 1 ] && [ "$i" -le ${#PEERS[@]} ] || die "No such number."
    echo "On the main PC, run:   sudo python3 /opt/pc-control/devices.py pair"
    install -d -m 700 "$AUX_DIR"
    aux_install
    python3 -I "$AUX_DIR/current/report.py" pair "${PEERS[$((i - 1))]}"
    aux_units
    systemctl --user enable --now pc-control-report.timer
    systemctl --user start pc-control-report.service
    say "Done. This computer's counts appear under Claude stats on your page."
}

# ---------------------------------------------------------------- main PC
STATE_DIR=/var/lib/pc-control-update  # the updater's folder: what it looked up (the check writes here)
KEEP_DIR=/var/lib/pc-control-keep  # only the install writes here; installed.deb is the package that is installed now

# Everything that goes on this PC comes from one package, built from this checkout. It is installed first and the
# package's own script then sets up the services (and clears out what an older setup left), so a failure before
# that changes nothing. Also used for updates; `dpkg -i` puts the same version in again, which apt would not.
install_package() {
    local name=$1 deb deps
    [[ $USER =~ ^[a-z_][a-z0-9_-]{0,31}$ && $name =~ ^[a-z0-9-]{1,63}$ ]] || die "Unexpected characters in the user or computer name."
    need dpkg-deb
    python3 -I "$HERE/tools/build_deb.py" "$TMP" >/dev/null
    deb=$TMP/pc-control.deb
    # Which user and PC name this is: read when the login program starts and when the login page is served.
    sudo install -d -m 755 /etc/pc-control
    printf '{"desk_user": "%s", "pc_name": "%s"}\n' "$USER" "$name" | sudo tee /etc/pc-control/install.json >/dev/null
    sudo chown root:root /etc/pc-control/install.json
    sudo chmod 644 /etc/pc-control/install.json
    echo "d /run/pc-control 2750 $USER pcctl -" | sudo tee /etc/tmpfiles.d/pc-control.conf >/dev/null
    # the names in Depends (the first of a choice, without version rules)
    mapfile -t deps < <(dpkg-deb -f "$deb" Depends | tr ',' '\n' | sed 's/|.*//; s/(.*)//; s/:.*//; s/[[:space:]]//g' | grep .)
    sudo apt-get install -y "${deps[@]}"
    # In a folder only root can change, where root-run programs find it (also what an update goes back to).
    sudo install -d -m 755 -o root -g root "$KEEP_DIR"
    sudo install -m 644 -o root -g root "$deb" "$KEEP_DIR/installing.deb"
    sudo dpkg --force-confnew -i "$KEEP_DIR/installing.deb" || { sudo rm -f "$KEEP_DIR/installing.deb"; die "The package could not be installed."; }
    sudo mv -f "$KEEP_DIR/installing.deb" "$KEEP_DIR/installed.deb"
}

restart_helpers() {  # the ones in your desktop session: session.sh starts them again
    pkill -f '^/usr/bin/python3 /opt/pc-control/(launcher|blackout)\.py$' || true
}

# OpenWrt 25.12 and later use apk; older releases use opkg
router_packages() {
    local found
    found=$("${SSH[@]}" 'if command -v apk >/dev/null; then echo apk; elif command -v opkg >/dev/null; then echo opkg; fi')
    case $found in
        apk) PKG_UPDATE="apk update"; PKG_ADD="apk add" ;;
        opkg) PKG_UPDATE="opkg update"; PKG_ADD="opkg install" ;;
        *) die "This router does not look like OpenWrt." ;;
    esac
}

router_add() { "${SSH[@]}" "$PKG_UPDATE && $PKG_ADD $*"; }

# Can the router open an https address? The router looks for updates on github.com. If not, say why in plain words and
# offer what may fix it. This is not fatal: the page works without it, and the PC brings the router the release's files when
# it asks it to update (see tell_router in files/updater.py).
router_https() {
    local rc=0 try
    for try in 1 2; do
        rc=0
        "${SSH[@]}" 'uclient-fetch -q -O /dev/null https://github.com' || rc=$?
        [ "$rc" != 0 ] || return 0
        case $rc in
            1)
                echo "The router cannot open secure (https) addresses: it has no SSL library."
                [ "$try" = 1 ] && ask "Install libustream-mbedtls and ca-bundle on the router?" || break
                router_add libustream-mbedtls ca-bundle || echo "That could not be installed." ;;
            5)
                echo "The router did not trust github.com's certificate. Its clock may be wrong (check the date on the router), or it needs ca-bundle."
                [ "$try" = 1 ] && ask "Install ca-bundle on the router?" || break
                router_add ca-bundle || echo "That could not be installed." ;;
            4)
                echo "The router could not reach github.com. Check that the router itself is online."
                break ;;
            *)
                echo "The router could not open github.com (code $rc)."
                break ;;
        esac
    done
    echo "The page will still work. Until this is fixed, the router gets its updates through this PC, which brings it the files (the router still checks their signature itself)."
}

router_setup() {
    say "Router (OpenWrt): it shows the page and wakes the PC"
    local gateway answer
    gateway=$(ip -4 route show default | awk '{print $3; exit}')
    [ -n "${ADDRESS:-}" ] || echo "Press Enter to use the address shown. The password is asked afterwards."
    while [ -z "${ADDRESS:-}" ]; do
        read -rp "Router address [$gateway]: " answer
        answer=${answer:-$gateway}
        # Only an address goes further: a password typed here by mistake must not be looked up as a name.
        [[ $answer =~ ^([0-9]{1,3}(\.[0-9]{1,3}){3}|[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+)$ ]] && break
        printf '\033[1A\033[2K'  # and it does not stay on the screen
        echo "That is not an address. Do not type the password here: just press Enter."
    done
    ROUTER=root@${ADDRESS:-$answer}
    echo "ssh asks for the router password. Nothing here stores it."
    SSH=(ssh -o ControlMaster=auto -o ControlPersist=120 -o "ControlPath=$TMP/ssh-%C" "$ROUTER")
    "${SSH[@]}" true
    router_packages
    if ! "${SSH[@]}" 'lua -e "require \"nixio\"" 2>/dev/null'; then
        ask "Install lua and luci-lib-nixio on the router?" || die "The page needs them."
        router_add lua luci-lib-nixio
    fi
    if ! "${SSH[@]}" 'command -v tailscale >/dev/null'; then
        ask "Install Tailscale on the router?" || die "The router needs Tailscale."
        router_add tailscale
    fi
    if ! "${SSH[@]}" 'command -v usign >/dev/null'; then
        ask "Install usign on the router? It is what checks that an update really comes from this project." ||
            die "Without usign the router cannot check its updates. Run setup again to install it."
        router_add usign
    fi
    router_https
    "${SSH[@]}" 'tailscale status >/dev/null 2>&1' ||
        die "Sign the router in to the SAME Tailscale account (ssh $ROUTER, then: tailscale up), then run setup again."
    ROUTER_DNS=$("${SSH[@]}" 'tailscale status --json' | python3 -I -c '
import json, sys
print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
    [[ $ROUTER_DNS == *."${DNSNAME#*.}" ]] || die "The router is on a different tailnet from this PC."
}

# The router's updater: beside the page's program, with the keys it trusts, the version it has and a cron line
# (the steps, in order, are in router/setup-on-router.sh, which runs on the router).
router_updater() {
    local version
    version=$(cat "$HERE/VERSION")
    [[ $version =~ ^v[0-9]{1,6}(\.[0-9]{1,6}){0,2}$ ]] || die "VERSION does not hold a version number."
    "${SSH[@]}" 'umask 022; mkdir -p /etc/pc-wake && cat > /etc/pc-wake/pc-wake-update.setup' < "$HERE/router/pc-wake-update"
    "${SSH[@]}" 'umask 022; cat > /etc/pc-wake/release-keys.pub.setup' < "$SRC/release-keys.pub"
    "${SSH[@]}" "sh -s $version" < "$HERE/router/setup-on-router.sh"
}

router_install() {
    local nic=$1 mac=$2 name=$3 pc_ip broadcast rustdesk
    # these are written into a Lua file the router runs, so only plain characters get through
    local v
    for v in "$LOGIN" "$ROUTER_DNS" "$DNSNAME"; do
        [[ $v =~ ^[A-Za-z0-9@._+-]+$ ]] || die "Unexpected characters in a Tailscale name or login."
    done
    [[ $mac =~ ^[0-9a-f:]{17}$ ]] || die "Unexpected network card address."
    read -r pc_ip broadcast < <(ip -4 -o addr show dev "$nic" | awk '{split($4, a, "/"); print a[1], $6; exit}')
    rustdesk=$(sudo rustdesk --get-id 2>/dev/null | tr -cd '0-9' || true)
    printf 'return {\n\tlogin = "%s",\n\tpage_origin = "https://%s:8765",\n\tpc_host = "%s",\n\tmac = "%s",\n\tpc_ip = "%s",\n\tbroadcast = "%s",\n\tname = "%s",\n\trustdesk_id = "%s",\n}\n' \
        "$LOGIN" "$ROUTER_DNS" "$DNSNAME" "$mac" "$pc_ip" "$broadcast" "$name" "$rustdesk" |
        "${SSH[@]}" 'umask 077; mkdir -p /etc/pc-wake && cat > /etc/pc-wake/site.lua'
    router_program > "$TMP/pc-wake.lua"
    # Only a file that loads replaces the working page, and the one before it is kept.
    "${SSH[@]}" 'f=/etc/pc-wake/pc-wake.lua; cat > $f.new && lua -e "assert(loadfile(\"$f.new\"))" || { rm -f $f.new; exit 1; }
        [ ! -f $f ] || cp $f $f.bak; mv $f.new $f && chmod 644 $f' < "$TMP/pc-wake.lua"
    "${SSH[@]}" 'cat > /etc/init.d/pc-wake && chmod 755 /etc/init.d/pc-wake && /etc/init.d/pc-wake enable && /etc/init.d/pc-wake restart' < "$HERE/router/pc-wake.init"
    router_updater
    "${SSH[@]}" 'tailscale serve --bg --https=8765 http://127.0.0.1:8765'
    mkdir -p -m 700 "${PAGE_STAMP%/*}"
    printf '%s\n%s\n' "${ROUTER#root@}" "$(page_hash)" > "$PAGE_STAMP"
}

main_setup() {
    need apt-get "the main PC setup supports Debian, Ubuntu and Linux Mint"
    need sudo
    local name
    name=$(hostname | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')
    TMP=$(mktemp -d)
    trap 'rm -rf "$TMP"' EXIT
    if [ -f /etc/pc-control/config.json ] && [ ! -f /etc/pc-control/unfinished ]; then
        say "Already set up: updating the files"
        install_package "$name"
        restart_helpers
        echo "Updated."
        echo "To update the page on the router too, run: ./setup.sh page"
        return
    fi
    [[ ${XDG_CURRENT_DESKTOP:-} == *Cinnamon* && ${XDG_SESSION_TYPE:-} == x11 ]] ||
        ask "This was built for Cinnamon on X11; screen blanking and locking may not work here. Continue?" || exit 1
    need nmcli
    need ssh
    confirm_tailnet

    local nic mac conn
    nic=$(ip -4 route show default | awk '{print $5; exit}')
    [ -n "$nic" ] && [ ! -d "/sys/class/net/$nic/wireless" ] || die "Wake-on-LAN needs a wired connection."
    mac=$(cat "/sys/class/net/$nic/address")
    conn=$(nmcli -g GENERAL.CONNECTION device show "$nic")
    router_setup

    say "Packages and files"
    sudo apt-get update
    id pcctl >/dev/null 2>&1 || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin pcctl
    (umask 077; python3 -I - "$LOGIN" "$DNSNAME" "$ROUTER_DNS" > "$TMP/config.json" <<'PY'
import json, sys
login, dns, router = sys.argv[1:]
page = "https://" + router + ":8765"
json.dump({"allowed_logins": [login], "allowed_origins": [page],
           "login_origin": "https://" + dns, "wake_url": page + "/"}, sys.stdout, indent=2)
PY
    )
    sudo install -d -m 755 /etc/pc-control
    sudo touch /etc/pc-control/unfinished  # a setup that stops halfway starts over next time
    sudo install -m 640 "$TMP/config.json" /etc/pc-control/config.json
    sudo chown root:pcctl /etc/pc-control/config.json
    install_package "$name"

    say "Publish the PC's side to your tailnet only (never the internet)"
    echo "If a link to enable Serve or HTTPS is printed, open it and this will continue."
    sudo tailscale serve --bg --https=443 unix:/run/pc-panel/panel.sock

    say "Wake-on-LAN (also turn it on in your BIOS/UEFI)"
    sudo nmcli connection modify "$conn" 802-3-ethernet.wake-on-lan magic
    sudo ethtool -s "$nic" wol g
    echo "ACTION==\"add\", SUBSYSTEM==\"net\", ATTR{address}==\"$mac\", ATTR{device/power/wakeup}=\"enabled\"" |
        sudo tee /etc/udev/rules.d/90-pc-control-wol.rules >/dev/null

    if ask "Install RustDesk for remote screen access (official release from GitHub, about 26 MB)?"; then
        local deb=rustdesk-1.5.4-x86_64.deb
        [ "$(dpkg --print-architecture)" = amd64 ] || die "This installs the 64-bit PC version only."
        curl -fL --proto '=https' -o "$TMP/$deb" "https://github.com/rustdesk/rustdesk/releases/download/1.5.4/$deb"
        echo "a211bbc1bc90c613fc337d3d93030f0e922a37bb6c53126f3a36a3c678f0a696  $TMP/$deb" | sha256sum -c -
        chmod 755 "$TMP"  # apt reads the package as its own user; the other files in here stay private
        sudo apt-get install -y "$TMP/$deb"
        sudo systemctl enable --now rustdesk
        echo "In RustDesk > Settings > Security: set a strong permanent password, allow only it, and turn on 2FA."
    fi
    if command -v ufw >/dev/null; then
        echo
        [ -z "${SSH_CONNECTION:-}" ] || echo "WARNING: you are connected over SSH. Blocking incoming connections can lock you out."
        if ask "Block all unsolicited incoming connections with the ufw firewall?"; then
            sudo ufw default deny incoming
            sudo ufw default allow outgoing
            sudo ufw --force enable
        fi
    fi
    router_install "$nic" "$mac" "$name"
    sudo rm -f /etc/pc-control/unfinished
    say "Done. Restart once, then open:  https://$ROUTER_DNS:8765/"
}

main_uninstall() {  # leaves RustDesk, Tailscale, the firewall and the router
    ask "Remove pc-control from this PC?" || return 0
    local nic conn
    nic=$(ip -4 route show default | awk '{print $5; exit}')
    conn=$(nmcli -g GENERAL.CONNECTION device show "$nic" 2>/dev/null || true)
    sudo tailscale serve --https=443 off || true
    sudo systemctl disable --now pc-panel pc-login pc-state || true
    sudo systemctl disable --now pc-control-update.timer || true
    sudo systemctl stop pc-control-update-auto.service pc-control-update.service pc-control-update-check.service || true
    pkill -f '^/bin/sh /opt/pc-control/session\.sh (launcher|blackout)$' || true  # or it would start them again
    restart_helpers
    # the package takes its own files away (and its record of what it enabled); the rest are older copies and what setup wrote
    if dpkg -s pc-control >/dev/null 2>&1; then sudo dpkg --purge pc-control || true; fi
    sudo rm -f /usr/lib/systemd/system-sleep/pc-control /etc/systemd/system/pc-{panel,login,state}.service /etc/pam.d/pc-login \
        /etc/systemd/sleep.conf.d/50-pc-control.conf /etc/xdg/autostart/pc-control-*.desktop /etc/lightdm/lightdm.conf.d/99-pc-control-once.conf \
        /etc/polkit-1/rules.d/49-pc-control.rules /etc/tmpfiles.d/pc-control.conf /etc/udev/rules.d/90-pc-control-wol.rules
    sudo rm -rf /opt/pc-control /etc/pc-control /run/pc-control /var/lib/pc-panel /var/lib/pc-login "$STATE_DIR" "$KEEP_DIR" /var/lib/pc-control
    [ -z "$conn" ] || sudo nmcli connection modify "$conn" 802-3-ethernet.wake-on-lan default || true
    sudo systemctl daemon-reload
    sudo userdel pcctl || true
    rm -f "$PAGE_STAMP"
    echo "Removed. On the router: /etc/init.d/pc-wake disable && /etc/init.d/pc-wake stop, and take the pc-wake-update line out of /etc/crontabs/root"
}

page_only() {  # put a newer page on an already set up router
    confirm_tailnet
    if [ -z "${TMP:-}" ]; then
        TMP=$(mktemp -d)
        trap 'rm -rf "$TMP"' EXIT
    fi
    router_setup
    local nic
    nic=$(ip -4 route show default | awk '{print $5; exit}')
    router_install "$nic" "$(cat "/sys/class/net/$nic/address")" "$(hostname | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')"
    echo "Page updated."
}

update() {
    if [ -f "$HOME/.config/pc-control/aux.json" ]; then
        say "Updating this extra computer"
        install -d -m 700 "$AUX_DIR"
        aux_install
        aux_units
        systemctl --user start pc-control-report.service
        echo "Updated."
        return
    fi
    [ -f "$CONF/config.json" ] && [ ! -f "$CONF/unfinished" ] || die "Not set up yet: run ./setup.sh"
    say "Updating this PC"
    TMP=$(mktemp -d)
    trap 'rm -rf "$TMP"' EXIT
    install_package "$(hostname | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')"
    restart_helpers
    local saved=() ADDRESS EXPECT
    [ ! -f "$PAGE_STAMP" ] || mapfile -t saved < "$PAGE_STAMP"
    if [ "${saved[1]:-}" = "$(page_hash)" ]; then
        echo "Updated. The page on the router is already current."
        return
    fi
    say "The page changed: putting it on the router"
    ADDRESS=${saved[0]:-$(ip -4 route show default | awk '{print $3; exit}')}
    EXPECT=$(sudo python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["allowed_logins"][0])' "$CONF/config.json")
    page_only
}

case ${1:-} in
    update) update ;;
    remove) aux_remove ;;
    page) page_only ;;
    uninstall)  # an extra computer only ever had the reporter
        if [ -f "$HOME/.config/pc-control/aux.json" ]; then
            if ask "Stop this computer sending its stats and remove pc-control?"; then aux_remove; fi
        else
            main_uninstall
        fi ;;
    "")
        echo "What is this computer?"
        echo "  1) Main PC: the one you wake and control"
        echo "  2) Extra or portable computer: only adds its Claude stats to the main PC"
        read -rp "1 or 2: " role
        case $role in
            1) main_setup ;;
            2) aux_setup ;;
            *) die "Type 1 or 2." ;;
        esac ;;
    *) die "Usage: ./setup.sh [page|update|remove|uninstall]" ;;
esac
