# Установка BelPhoto на Arch Linux — коротко по шагам

1. **Скопируй папку `BelPhoto`** на компьютер с Arch Linux.

2. **Инструменты сборки** (если ещё нет):
   ```bash
   sudo pacman -S base-devel
   ```

3. **Собери и установи пакет** (зависимости подтянутся сами):
   ```bash
   cd BelPhoto
   makepkg -si
   ```

4. **Опционально** — WebP и цветные эмодзи:
   ```bash
   sudo pacman -S webp-pixbuf-loader noto-fonts-emoji
   ```

5. **Назначь просмотрщиком по умолчанию:**
   ```bash
   xdg-mime default belphoto.desktop image/png image/jpeg image/gif image/bmp image/webp image/tiff
   ```

6. **Проверь:**
   ```bash
   xdg-mime query default image/png   # должно вывести: belphoto.desktop
   ```
   Двойной клик по любому фото → откроется BelPhoto.

**Готово.** Управление: `←`/`→` — листать, колесо — zoom, `E` — пометки, `Ctrl+S` — сохранить копией.

Если кнопки редактирования не появляются — установлен старый билд:
`pacman -Q belphoto` (сверьте с `pkgrel` в PKGBUILD), обновите `makepkg -si`
и перезапустите приложение. Версию установленного пакета показывает `pacman -Q belphoto`.

Удаление: `sudo pacman -R belphoto`
