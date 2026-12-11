# Maintainer: BelPhoto project
# Локальная сборка из каталога проекта: makepkg -si
pkgname=belphoto
pkgver=0.1.0
pkgrel=37
pkgdesc="Минимальный просмотрщик фото с пометками (стрелки, текст, эмодзи) и сохранением новой копией"
arch=(any)
license=(MIT)
depends=(python python-gobject gtk3 gdk-pixbuf2 python-cairo)
makedepends=(python-build python-installer python-setuptools python-wheel)
optdepends=(
  'webp-pixbuf-loader: поддержка WebP'
  'noto-fonts-emoji: цветные эмодзи'
)
source=()
sha256sums=()

prepare() {
  cd "$startdir"
  # Internal build metadata; not displayed in the window content.
  sed -i "s/^BUILD = .*/BUILD = \"${pkgrel}\"/" src/belphoto/_buildinfo.py
}

build() {
  cd "$startdir"
  # Стандарт Arch для Python-пакетов: сборка wheel без сетевой изоляции.
  python -m build --wheel --no-isolation
}

package() {
  cd "$startdir"
  # installer вместо pip: не упирается в PEP 668 (externally-managed-environment).
  python -m installer --destdir="$pkgdir" dist/*.whl
  install -Dm644 data/belphoto.desktop \
    "$pkgdir/usr/share/applications/belphoto.desktop"
  for size in 16x16 22x22 24x24 32x32 48x48 64x64 128x128 256x256 512x512; do
    install -Dm644 "data/icons/hicolor/$size/apps/belphoto.png" \
      "$pkgdir/usr/share/icons/hicolor/$size/apps/belphoto.png"
  done
  for icon in data/icons/hicolor/scalable/actions/*.svg; do
    install -Dm644 "$icon" \
      "$pkgdir/usr/share/icons/hicolor/scalable/actions/$(basename "$icon")"
  done
}
