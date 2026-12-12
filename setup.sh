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
page_hash() { { router_program; cat "$HERE/router/pc-wake.init"; } | sha256sum | cut -d' ' -f1; }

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

aux_remove() {
    systemctl --user disable --now pc-control-report.timer 2>/dev/null || true
    rm -f "$UNITS"/pc-control-report.{service,timer} "$HOME/.config/pc-control/aux.json"
    rm -f "$AUX_DIR"/report.py "$AUX_DIR"/stats.py
    systemctl --user daemon-reload
    echo "Removed. On the main PC:  sudo python3 /opt/pc-control/devices.py remove $(hostname | cut -c1-24)"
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
    install -m 644 "$SRC"/report.py "$SRC"/stats.py "$AUX_DIR"/
    python3 -I "$AUX_DIR/report.py" pair "${PEERS[$((i - 1))]}"
    mkdir -p "$UNITS"
    cat > "$UNITS/pc-control-report.service" <<'UNIT'
[Unit]
Description=Send Claude Code token counts to the main PC

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I %h/.local/share/pc-control/report.py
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
    systemctl --user enable --now pc-control-report.timer
    systemctl --user start pc-control-report.service
    say "Done. This computer's counts appear under Claude stats on your page."
}

# ---------------------------------------------------------------- main PC
install_files() {  # also used for updates
    local name=$1
    sudo install -d -m 755 /opt/pc-control /etc/pc-control
    sudo install -m 644 "$SRC"/{panel,launcher,blackout,pc-login,projects,stats,devices,session_wrap}.py \
        "$SRC"/{claude_sessions,display,masking,models,plan,procs,transcripts}.py "$SRC"/login.{html,css,js} "$SRC"/models.json "$HERE"/VERSION /opt/pc-control/
    sudo install -m 755 "$SRC"/{tell-router,review,session,claude-code}.sh /opt/pc-control/
    sudo sed -i "s/@DESK_USER@/$USER/g" /opt/pc-control/pc-login.py /opt/pc-control/login.html
    sudo sed -i "s/@PC_NAME@/$name/g" /opt/pc-control/login.html
    sudo install -D -m 755 "$SRC"/sleep-hook.sh /usr/lib/systemd/system-sleep/pc-control
    sudo install -D -m 644 "$SRC"/50-pc-control-sleep.conf /etc/systemd/sleep.conf.d/50-pc-control.conf
    sudo install -m 644 "$SRC"/{pc-state,pc-login,pc-panel}.service /etc/systemd/system/
    sudo install -m 644 "$SRC"/pc-login.pam /etc/pam.d/pc-login
    sudo install -m 644 "$SRC"/49-pc-control.rules /etc/polkit-1/rules.d/
    sudo install -m 644 "$SRC"/pc-control-*.desktop /etc/xdg/autostart/
    echo "d /run/pc-control 2750 $USER pcctl -" | sudo tee /etc/tmpfiles.d/pc-control.conf >/dev/null
    sudo systemd-tmpfiles --create /etc/tmpfiles.d/pc-control.conf
    sudo systemctl daemon-reload
    sudo systemctl enable pc-panel pc-login pc-state
    sudo systemctl start pc-state
    sudo systemctl restart pc-login pc-panel
}

restart_helpers() {  # the ones in your desktop session: session.sh starts them again
    pkill -f '^/usr/bin/python3 /opt/pc-control/(launcher|blackout)\.py$' || true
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
    "${SSH[@]}" 'command -v opkg >/dev/null' || die "This router does not look like OpenWrt."
    if ! "${SSH[@]}" 'lua -e "require \"nixio\"" 2>/dev/null'; then
        ask "Install lua and luci-lib-nixio on the router?" || die "The page needs them."
        "${SSH[@]}" 'opkg update && opkg install lua luci-lib-nixio'
    fi
    if ! "${SSH[@]}" 'command -v tailscale >/dev/null'; then
        ask "Install Tailscale on the router?" || die "The router needs Tailscale."
        "${SSH[@]}" 'opkg update && opkg install tailscale'
    fi
    "${SSH[@]}" 'tailscale status >/dev/null 2>&1' ||
        die "Sign the router in to the SAME Tailscale account (ssh $ROUTER, then: tailscale up), then run setup again."
    ROUTER_DNS=$("${SSH[@]}" 'tailscale status --json' | python3 -I -c '
import json, sys
print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
    [[ $ROUTER_DNS == *."${DNSNAME#*.}" ]] || die "The router is on a different tailnet from this PC."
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
    "${SSH[@]}" 'tailscale serve --bg --https=8765 http://127.0.0.1:8765'
    mkdir -p -m 700 "${PAGE_STAMP%/*}"
    printf '%s\n%s\n' "${ROUTER#root@}" "$(page_hash)" > "$PAGE_STAMP"
}

main_setup() {
    need apt-get "the main PC setup supports Debian, Ubuntu and Linux Mint"
    need sudo
    local name
    name=$(hostname | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')
    if [ -f /etc/pc-control/config.json ] && [ ! -f /etc/pc-control/unfinished ]; then
        say "Already set up: updating the files"
        install_files "$name"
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
    TMP=$(mktemp -d)
    trap 'rm -rf "$TMP"' EXIT
    router_setup

    say "Packages and files"
    sudo apt-get update
    sudo apt-get install -y python3-pam ethtool curl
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
    install_files "$name"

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
    pkill -f '^/bin/sh /opt/pc-control/session\.sh (launcher|blackout)$' || true  # or it would start them again
    restart_helpers
    sudo rm -f /usr/lib/systemd/system-sleep/pc-control /etc/systemd/system/pc-{panel,login,state}.service /etc/pam.d/pc-login \
        /etc/systemd/sleep.conf.d/50-pc-control.conf /etc/xdg/autostart/pc-control-*.desktop /etc/lightdm/lightdm.conf.d/99-pc-control-once.conf \
        /etc/polkit-1/rules.d/49-pc-control.rules /etc/tmpfiles.d/pc-control.conf /etc/udev/rules.d/90-pc-control-wol.rules
    sudo rm -rf /opt/pc-control /etc/pc-control /run/pc-control /var/lib/pc-panel /var/lib/pc-login
    [ -z "$conn" ] || sudo nmcli connection modify "$conn" 802-3-ethernet.wake-on-lan default || true
    sudo systemctl daemon-reload
    sudo userdel pcctl || true
    rm -f "$PAGE_STAMP"
    echo "Removed. On the router: /etc/init.d/pc-wake disable && /etc/init.d/pc-wake stop"
}

page_only() {  # put a newer page on an already set up router
    confirm_tailnet
    TMP=$(mktemp -d)
    trap 'rm -rf "$TMP"' EXIT
    router_setup
    local nic
    nic=$(ip -4 route show default | awk '{print $5; exit}')
    router_install "$nic" "$(cat "/sys/class/net/$nic/address")" "$(hostname | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')"
    echo "Page updated."
}

update() {
    if [ -f "$HOME/.config/pc-control/aux.json" ]; then
        say "Updating this extra computer"
        install -m 644 "$SRC"/report.py "$SRC"/stats.py "$AUX_DIR"/
        systemctl --user start pc-control-report.service
        echo "Updated."
        return
    fi
    [ -f "$CONF/config.json" ] && [ ! -f "$CONF/unfinished" ] || die "Not set up yet: run ./setup.sh"
    say "Updating this PC"
    install_files "$(hostname | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')"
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
