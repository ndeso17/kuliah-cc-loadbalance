#!/usr/bin/env bash
# 01-gns3-venv.sh: pasang GNS3 2.2 (server + GUI) di virtualenv user-space
# Tidak butuh root.
set -euo pipefail

GNS3_VERSION="2.2.63"
VENV_DIR="$HOME/.local/share/gns3-venv"
BIN_DIR="$HOME/.local/bin"

echo "==> Membuat venv di $VENV_DIR"
python3 -m venv "$VENV_DIR" 2>/dev/null || {
    python3 -m venv --without-pip "$VENV_DIR"
    curl -sS https://bootstrap.pypa.io/get-pip.py | "$VENV_DIR/bin/python"
}

"$VENV_DIR/bin/pip" install --upgrade pip wheel setuptools

# gns3-gui 2.2.63 mengimpor PyQt6 (gns3/qt/__init__.py). Kalau hanya PyQt5
# yang terpasang, GUI gagal dengan "No module named 'sip'" lalu
# "Can't import Qt modules". Jadi PyQt6 yang wajib, bukan PyQt5.
echo "==> Install gns3-server==$GNS3_VERSION gns3-gui==$GNS3_VERSION + PyQt6"
"$VENV_DIR/bin/pip" install "gns3-server==$GNS3_VERSION" "gns3-gui==$GNS3_VERSION" PyQt6 PyQt6-sip

mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/gns3server" <<EOF
#!/usr/bin/env bash
exec "$VENV_DIR/bin/gns3server" "\$@"
EOF
cat > "$BIN_DIR/gns3" <<EOF
#!/usr/bin/env bash
exec "$VENV_DIR/bin/gns3" "\$@"
EOF
chmod +x "$BIN_DIR/gns3server" "$BIN_DIR/gns3"

echo "==> Versi:"
"$VENV_DIR/bin/gns3server" --version

echo "==> Cek modul Qt (PyQt6) yang dipakai GUI:"
"$VENV_DIR/bin/python" -c "from gns3.qt import QtCore, QtWidgets, QtSvg, QtSvgWidgets; print('Qt', QtCore.QT_VERSION_STR, 'OK')"
