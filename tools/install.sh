#!/bin/sh
# Runs on the engineer's machine, from inside the unpacked installer of Linux (DESIGN.md 40.5).
# It needs no internet. It writes only under the home folder, and asks no administrator right, but for
# one setting of the system that Bogolang's own ping may need: see the end of this file.
set -eu

home="${XDG_DATA_HOME:-$HOME/.local/share}"
dest="$home/bogolang"
bin="$HOME/.local/bin"
here=$(dirname "$(readlink -f "$0")")

# the first installer is for the common family of Linux: the one built on the GNU C library
if ! "$here/Bogolang/engine/@ENGINE@/bin/python3" -I -c "pass" 2>/dev/null; then
    echo "Bogolang cannot run on this machine: its engine does not start here."
    echo "It needs a 64-bit x86 Linux built on the GNU C library, such as Ubuntu, Debian or Red Hat."
    exit 1
fi

if [ -d "$dest" ]; then
    echo "Replacing the Bogolang in $dest"
    rm -rf "$dest"
fi
mkdir -p "$home" "$bin"
cp -a "$here/Bogolang" "$dest"
ln -sf "$dest/bin/bogo" "$bin/bogo"

# "Bogolang Shell" in the applications menu. On a machine with no desktop this changes nothing.
apps="$home/applications"
mkdir -p "$apps" "$home/icons/hicolor/48x48/apps" "$home/icons/hicolor/256x256/apps"
data="$dest/engine/@ENGINE@/lib/python@ENGINE@/site-packages/bogolang/data"
cp "$data/icon-48.png" "$home/icons/hicolor/48x48/apps/bogolang.png"
cp "$data/icon-256.png" "$home/icons/hicolor/256x256/apps/bogolang.png"
cat > "$apps/bogolang-shell.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Bogolang Shell
Comment=The shell of Bogolang, a language for network engineers
Exec="$dest/bin/bogo" shell
Icon=bogolang
Terminal=true
Categories=Development;Network;
EOF

echo "Bogolang @VERSION@ is installed in $dest"

# Bogolang's own ping uses the ICMP socket for ordinary users. A setting of the system can refuse it
# (DESIGN.md 53.8, 58.6). Opening it is the one thing here that needs the administrator password,
# and it is asked first. It writes one file outside the home folder; bogo uninstall offers to remove it.
py="$dest/engine/@ENGINE@/bin/python3"
conf=/etc/sysctl.d/60-bogolang-ping.conf
can_ping() {
    "$py" -I -c "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP).close()" 2>/dev/null
}
if ! can_ping; then
    answer=n
    if [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
        echo
        echo "Bogolang's own ping needs one setting of this system, which is closed here."
        echo "Opening it needs the administrator password, once. Without it, ping() uses the ping command of the system."
        printf "Open it now? [y/N] "
        read answer || answer=n
    fi
    case "$answer" in
        y|Y|yes|Yes|YES)
            # the wide value first; some systems (a container) accept only the narrower one
            for range in "0 2147483647" "0 65535"; do
                if sudo sh -c "printf 'net.ipv4.ping_group_range = %s\n' '$range' > $conf && chmod 644 $conf && sysctl -q -p $conf" 2>/dev/null; then
                    break
                fi
            done
            if can_ping; then
                echo "The setting is open. It is kept in $conf"
            else
                sudo rm -f "$conf" 2>/dev/null || true
                echo "The setting could not be opened. ping() uses the ping command of the system."
            fi ;;
        *)
            echo "ping() will use the ping command of the system. To open the setting later, an administrator runs:"
            echo "    sudo sh -c \"echo 'net.ipv4.ping_group_range = 0 2147483647' > $conf && sysctl -p $conf\"" ;;
    esac
fi
case ":$PATH:" in
    *":$bin:"*) echo "Type: bogo --help" ;;
    *) echo "The command is $bin/bogo"
       echo "That folder is not on your PATH yet. Add this line to ~/.profile, then log in again:"
       echo "    export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
echo "To remove Bogolang later: bogo uninstall"
