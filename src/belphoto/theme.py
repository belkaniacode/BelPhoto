"""Дизайн-система BelPhoto «Studio Neutral».

Принципы (по практикам Lightroom/Capture One/Linear/Raycast/GNOME Loupe):
- нейтральный ахромный «darkroom» вокруг фото (ISO 3664): фото — единственный
  насыщенный элемент экрана;
- один акцент (фиолетовый, в тон иконке) только на главных действиях/состояниях;
- 4 уровня нейтральных поверхностей + полупрозрачные hairline-границы;
- единая высота контролов, скругления 8px / pill 999px, сетка 8pt;
- спокойные переходы 150ms ease, без декора.

Поверхности: canvas #141416, surface #1c1c1f, raised #232327, hover #2a2a30.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from .logging_conf import get_logger  # noqa: E402

log = get_logger(__name__)

_CSS = """
/* ===== Базовые поверхности и типографика ===== */
window, dialog, messagedialog {
  background-color: #141416;
  color: #e5e7eb;
  font-family: "Inter", "Cantarell", "Noto Sans", sans-serif;
  font-size: 13px;
}

/* ===== Headerbar =====
   Шапка — обычная полоса внутри окна (без CSD-титулбара): одна отрисовка,
   никаких повторных композитов при изменении размера окна.
   Кнопки окна (системные) рисует оконный менеджер — наших правил для них нет. */
.bp-header {
  background-color: #1c1c1f;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  padding: 6px 10px;
  min-height: 40px;
}
.bp-header-title {
  color: #f3f4f6;
  font-weight: 600;
  font-size: 14px;
}
.bp-header-subtitle { color: #9ca3af; font-size: 11px; }

headerbar {
  background-image: none;
  background-color: #1c1c1f;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  box-shadow: none;
}
headerbar .title {
  color: #f3f4f6;
  font-weight: 600;
  font-size: 14px;
}
headerbar .subtitle { color: #9ca3af; }
/* ===== Ghost-кнопки (базовый стиль) =====
   Кнопки окна (titlebutton) ИСКЛЮЧЕНЫ: их геометрию, цвета и hover
   полностью рисует системная тема — как во всех окнах системы. */
button:not(.titlebutton) {
  background-image: none;
  background-color: transparent;
  color: #d1d5db;
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 4px 10px;
  box-shadow: none;
  transition: background-color 150ms ease;
}
button:not(.titlebutton):hover { background-color: #2a2a30; }
button:not(.titlebutton):active,
button:not(.titlebutton):checked { background-color: #34343c; color: #ffffff; }
button:not(.titlebutton):disabled { color: #4b5563; background-color: transparent; }

/* Кнопки окна: никаких наших правил. Системная тема задаёт размер, форму
   (круглые/пилюли по вашей теме), цвета и hover — ровно как в остальных
   окнах системы. */

/* Круглые навигационные кнопки (symbolic-иконки центрируются GTK).
   Селекторы button.<class> обязаны быть не слабее ghost-базы
   button:not(.titlebutton) (специфичность (0,1,1)), иначе база победит. */
button.bp-nav {
  border-radius: 999px;
  min-width: 32px;
  min-height: 32px;
  padding: 0;
}
.bp-nav image {
  min-width: 16px;
  min-height: 16px;
}
button.bp-nav:disabled { color: #4b5563; background-color: transparent; }

/* Счётчик-пилюля с табличными цифрами */
.bp-counter {
  background-color: #232327;
  border-radius: 999px;
  padding: 3px 12px;
  color: #9ca3af;
  font-size: 12px;
  font-feature-settings: "tnum";
  margin-left: 4px;
}

/* Тумблер режима редактирования: фиолетовый только в активном состоянии */
button.bp-edit-toggle:checked {
  background-color: rgba(139, 92, 246, 0.18);
  color: #c4b5fd;
  border: 1px solid rgba(139, 92, 246, 0.35);
}

/* Главное действие — единственный насыщенный акцент */
button.bp-save {
  background-image: linear-gradient(to bottom, #8b5cf6, #7c3aed);
  color: #ffffff;
  font-weight: 600;
  border: none;
  border-radius: 8px;
  padding: 5px 14px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.4);
}
button.bp-save:hover {
  background-image: linear-gradient(to bottom, #9d74f8, #8b5cf6);
}
button.bp-save:active {
  background-image: linear-gradient(to bottom, #7c3aed, #6d28d9);
}
.bp-save label { color: #ffffff; }

/* Keycap-бейдж горячей клавиши */
.bp-keycap {
  background-color: rgba(255, 255, 255, 0.16);
  border-radius: 4px;
  padding: 1px 5px;
  font-size: 10px;
  color: rgba(255, 255, 255, 0.85);
  margin-left: 8px;
}

/* ===== Панель инструментов ===== */
.bp-toolbar {
  background-color: #18181b;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
.bp-toolbar-inner { padding: 8px 12px; }
.bp-toolbar-row { padding: 5px 8px; }

/* Tool buttons share the panel background, without separate pills. */
.bp-tools > button {
  border-radius: 6px;
  min-width: 30px;
  min-height: 30px;
  padding: 0;
}
.bp-tools > button:checked {
  background-color: #3f3f46;
  color: #ffffff;
}
button.bp-tool {
  min-width: 30px;
  min-height: 30px;
  padding: 0;
}

/* Цветовые свотчи: круглые, кольцо выбора */
button.bp-swatch {
  border-radius: 999px;
  min-width: 16px;
  min-height: 16px;
  padding: 0;
  border: 2px solid transparent;
  margin: 0 2px;
}
button.bp-swatch:checked {
  border: 2px solid #ffffff;
  box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.6);
}

/* Слайдер размера */
.bp-scale trough {
  background-color: #2a2a30;
  border-radius: 999px;
  min-height: 4px;
  border: none;
}
.bp-scale highlight {
  background-color: #8b5cf6;
  border-radius: 999px;
}
.bp-scale slider {
  background-color: #ffffff;
  border-radius: 999px;
  min-width: 16px;
  min-height: 16px;
  border: none;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.5);
}

.bp-sep {
  background-color: rgba(255, 255, 255, 0.08);
  margin: 4px 6px;
}
.bp-dim { color: #9ca3af; }

/* Крупные эмодзи в сетке выбора */
.bp-emoji-grid button {
  padding: 6px 8px;
}
.bp-emoji-grid button label {
  font-size: 22px;
}

/* ===== Статус-строка ===== */
.bp-status {
  color: #9ca3af;
  font-size: 12px;
  padding: 4px 12px;
  background-color: #18181b;
  border-top: 1px solid rgba(255, 255, 255, 0.05);
}

/* ===== Ошибки ===== */
.bp-error {
  background-color: #2a161a;
  border-left: 3px solid #ef4444;
}
.bp-error label { color: #fca5a5; }

/* ===== Плавающие панели ввода (внутри окна, не popover) ===== */
.bp-float-panel {
  background-color: #232327;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
  padding: 10px;
}
entry {
  background-color: #1c1c1f;
  background-image: none;
  color: #f3f4f6;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 8px;
  padding: 6px 10px;
}
entry:focus { border-color: #8b5cf6; }

/* ===== Скроллбары ===== */
scrollbar { background-color: transparent; }
scrollbar slider {
  background-color: #3f3f46;
  border-radius: 999px;
  min-width: 6px;
}
"""

_applied = False


def apply_theme() -> None:
    """Применить дизайн-систему ко всему приложению (идемпотентно)."""
    global _applied
    if _applied:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _applied = True
    log.info("[apply_theme] дизайн-система Studio Neutral применена")
    log.info("[FIX] theme: кнопки окна полностью системные (без наших правил), каскад button.<class> сохранён")
