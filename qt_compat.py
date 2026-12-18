from __future__ import annotations

from itertools import count
from typing import Any, Callable, cast

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QHBoxLayout,
    QWidget,
)


END = "end"


class StringVar(QObject):
    changed = Signal(str)

    def __init__(self, value: str = "") -> None:
        super().__init__()
        self._value = value

    def get(self) -> str:
        return self._value

    def set(self, value: str) -> None:
        self._value = str(value)
        self.changed.emit(self._value)

    def trace_add(self, _mode: str, callback: Callable[..., Any]) -> None:
        self.changed.connect(lambda _value: callback())


class BooleanVar(QObject):
    changed = Signal(bool)

    def __init__(self, value: bool = False) -> None:
        super().__init__()
        self._value = bool(value)

    def get(self) -> bool:
        return self._value

    def set(self, value: bool) -> None:
        self._value = bool(value)
        self.changed.emit(self._value)


def _qt_margins(value: Any) -> tuple[int, int, int, int]:
    if isinstance(value, tuple):
        if len(value) == 2:
            horizontal, vertical = value
            return horizontal, vertical, horizontal, vertical
        if len(value) == 4:
            return tuple(value)
    if isinstance(value, int):
        return value, value, value, value
    return 0, 0, 0, 0


def _layout_margins(horizontal: Any, vertical: Any) -> tuple[int, int, int, int]:
    left, right = horizontal if isinstance(horizontal, tuple) else (horizontal, horizontal)
    top, bottom = vertical if isinstance(vertical, tuple) else (vertical, vertical)
    return left, top, right, bottom


class LayoutWidget:
    def _init_layout_widget(self, parent: QWidget | None, padding: Any = 0) -> None:
        self._layout_parent = parent
        self._layout_padding = _qt_margins(padding)

    def _parent_widget(self) -> QWidget:
        parent = self._layout_parent
        if isinstance(parent, QMainWindow):
            central = parent.centralWidget()
            if central is None:
                central = QWidget(parent)
                parent.setCentralWidget(central)
            return central
        if parent is None:
            raise RuntimeError("A parent widget is required for layout.")
        return parent

    def _layout(self, kind: str) -> Any:
        return self._get_or_create_layout(self._parent_widget(), kind)

    def _own_layout(self, kind: str) -> Any:
        return self._get_or_create_layout(cast(QWidget, self), kind)

    def _get_or_create_layout(self, parent: QWidget, kind: str) -> Any:
        layout = parent.layout()
        if kind == "grid":
            expected: Any = QGridLayout
        elif kind == "horizontal":
            expected = QHBoxLayout
        else:
            expected = QVBoxLayout
        if layout is None:
            layout = (
                QGridLayout(parent) if kind == "grid"
                else QHBoxLayout(parent) if kind == "horizontal"
                else QVBoxLayout(parent)
            )
            layout.setContentsMargins(*self._layout_padding)
            if kind != "grid":
                layout.setSpacing(6)
        elif not isinstance(layout, expected):
            raise RuntimeError("Cannot mix incompatible layouts in one Qt widget.")
        return layout

    def pack(self, *, side: str = "top", fill: str = "", expand: bool = False,
             padx: Any = 0, pady: Any = 0, anchor: str = "", **_kwargs: Any) -> None:
        del anchor
        layout = self._layout("horizontal" if side in ("left", "right") else "vertical")
        margins = _layout_margins(padx, pady)
        widget = cast(QWidget, self)
        widget.setContentsMargins(*margins)
        policy = widget.sizePolicy()
        if fill in ("x", "both"):
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
        if fill in ("y", "both") or expand:
            policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        widget.setSizePolicy(policy)
        if side == "right":
            layout.insertWidget(0, widget, 1 if expand else 0)
        else:
            layout.addWidget(widget, 1 if expand else 0)

    def grid(self, *, row: int, column: int, sticky: str = "",
             padx: Any = 0, pady: Any = 0, rowspan: int = 1,
             columnspan: int = 1, **_kwargs: Any) -> None:
        layout = self._layout("grid")
        widget = cast(QWidget, self)
        widget.setContentsMargins(*_layout_margins(padx, pady))
        alignment = Qt.AlignmentFlag(0)
        if "w" in sticky and "e" not in sticky:
            alignment |= Qt.AlignmentFlag.AlignLeft
        if "e" in sticky and "w" not in sticky:
            alignment |= Qt.AlignmentFlag.AlignRight
        if "n" in sticky and "s" not in sticky:
            alignment |= Qt.AlignmentFlag.AlignTop
        if "s" in sticky and "n" not in sticky:
            alignment |= Qt.AlignmentFlag.AlignBottom
        layout.addWidget(widget, row, column, rowspan, columnspan, alignment)

    def columnconfigure(self, column: int, weight: int = 0, **_kwargs: Any) -> None:
        self._own_layout("grid").setColumnStretch(column, weight)

    def rowconfigure(self, row: int, weight: int = 0, **_kwargs: Any) -> None:
        self._own_layout("grid").setRowStretch(row, weight)

    def winfo_width(self) -> int:
        return cast(QWidget, self).width()

    def winfo_height(self) -> int:
        return cast(QWidget, self).height()

    def winfo_exists(self) -> bool:
        return not cast(QWidget, self).isHidden()


class Frame(LayoutWidget, QFrame):
    def __init__(self, master: QWidget, *, padding: Any = 0,
                 width: int | None = None, fg_color: str | None = None,
                 corner_radius: int = 0, **_kwargs: Any) -> None:
        QFrame.__init__(self, master)
        self._init_layout_widget(master, padding)
        if width is not None:
            self.setFixedWidth(width)
        if fg_color == "transparent":
            self.setStyleSheet("background: transparent; border: 0;")
        elif fg_color is not None:
            self.setStyleSheet(
                f"background: {fg_color}; border: 0; border-radius: {corner_radius}px;"
            )

    def configure(self, **kwargs: Any) -> None:
        height = kwargs.get("height")
        width = kwargs.get("width")
        if height is not None:
            self.setFixedHeight(height)
        if width is not None:
            self.setFixedWidth(width)


class LabelFrame(LayoutWidget, QGroupBox):
    def __init__(self, master: QWidget, *, text: str = "", padding: Any = 0,
                 height: int | None = None, **_kwargs: Any) -> None:
        QGroupBox.__init__(self, text, master)
        self._init_layout_widget(master, padding)
        if height is not None:
            self.setFixedHeight(height)

    def configure(self, **kwargs: Any) -> None:
        if "height" in kwargs:
            self.setFixedHeight(kwargs["height"])


class Label(LayoutWidget, QLabel):
    def __init__(self, master: QWidget, *, text: str = "", textvariable: StringVar | None = None,
                 wraplength: int | None = None, justify: str = "left", **kwargs: Any) -> None:
        QLabel.__init__(self, text, master)
        self._init_layout_widget(master)
        self.setWordWrap(wraplength is not None or "\n" in text)
        self.setAlignment(
            Qt.AlignmentFlag.AlignCenter if justify == "center"
            else Qt.AlignmentFlag.AlignRight if justify == "right"
            else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        style = kwargs.get("style", "")
        if style == "Title.TLabel":
            self.setStyleSheet("font: 700 20pt 'Segoe UI Variable Display', 'Segoe UI'; color: #f1f5f6; letter-spacing: 1px;")
        elif style == "Section.TLabel":
            self.setStyleSheet("font: 700 9pt 'Segoe UI Variable Text', 'Segoe UI'; color: #66c5ad; letter-spacing: 1px;")
        elif style == "Status.TLabel":
            self.setStyleSheet("font: 9pt 'Segoe UI Variable Text', 'Segoe UI'; color: #97a5aa;")
        elif style == "Panel.TLabel":
            self.setStyleSheet("font: 9.5pt 'Segoe UI Variable Text', 'Segoe UI'; color: #b7c2c5;")
        self._text_variable = textvariable
        if textvariable is not None:
            self.setText(textvariable.get())
            textvariable.changed.connect(self.setText)


class Entry(LayoutWidget, QLineEdit):
    def __init__(self, master: QWidget, *, textvariable: StringVar | None = None,
                 width: int | None = None, **_kwargs: Any) -> None:
        QLineEdit.__init__(self, master)
        self._init_layout_widget(master)
        if width:
            self.setFixedWidth(max(60, width * 9))
        if textvariable is not None:
            self.setText(textvariable.get())
            self.textChanged.connect(textvariable.set)
            textvariable.changed.connect(self.setText)

    def get(self) -> str:
        return self.text()

    def configure(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self.setEnabled(kwargs["state"] not in ("disabled", "readonly"))

    def focus_set(self) -> None:
        self.setFocus()


class Checkbutton(LayoutWidget, QCheckBox):
    def __init__(
        self,
        master: QWidget,
        *,
        text: str = "",
        variable: BooleanVar | None = None,
        **_kwargs: Any,
    ) -> None:
        QCheckBox.__init__(self, text, master)
        self._init_layout_widget(master)
        self._variable = variable
        if variable is not None:
            self.setChecked(variable.get())
            self.toggled.connect(variable.set)
            variable.changed.connect(self.setChecked)

    def configure(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self.setEnabled(kwargs["state"] not in ("disabled", "readonly"))


class Button(LayoutWidget, QPushButton):
    def __init__(self, master: QWidget, *, text: str = "", command: Callable[[], Any] | None = None,
                 width: int | None = None, height: int = 34, **_kwargs: Any) -> None:
        QPushButton.__init__(self, text, master)
        self._init_layout_widget(master)
        self.setMinimumHeight(height)
        if width:
            self.setMinimumWidth(width)
        if command is not None:
            self.clicked.connect(command)

    def configure(self, **kwargs: Any) -> None:
        if "text" in kwargs:
            self.setText(kwargs["text"])
        if "state" in kwargs:
            self.setEnabled(kwargs["state"] != "disabled")


class ComboBox(LayoutWidget, QComboBox):
    def __init__(self, master: QWidget, *, variable: StringVar | None = None,
                 values: tuple[str, ...] = (), state: str = "normal",
                 width: int | None = None, **_kwargs: Any) -> None:
        QComboBox.__init__(self, master)
        self._init_layout_widget(master)
        self.addItems(values)
        self.setEditable(state != "readonly")
        self.setEnabled(state != "disabled")
        if width:
            self.setMinimumWidth(width)
        self._text_variable = variable
        if variable is not None:
            self.setCurrentText(variable.get())
            self.currentTextChanged.connect(variable.set)
            variable.changed.connect(self.setCurrentText)

    def get(self) -> str:
        return self.currentText()

    def set(self, value: str) -> None:
        self.setCurrentText(value)

    def configure(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self.setEnabled(kwargs["state"] != "disabled")
            self.setEditable(kwargs["state"] not in ("readonly", "disabled"))


class Slider(LayoutWidget, QSlider):
    def __init__(self, master: QWidget, *, from_: float = 0, to: float = 1,
                 number_of_steps: int = 1, command: Callable[[float], Any] | None = None,
                 state: str = "normal", **_kwargs: Any) -> None:
        QSlider.__init__(self, Qt.Orientation.Horizontal, master)
        self._init_layout_widget(master)
        self._scale = max(number_of_steps, 1) / max(to - from_, 1)
        self._minimum_value = from_
        self.setRange(round(from_ * self._scale), round(to * self._scale))
        self.setEnabled(state != "disabled")
        if command is not None:
            self.valueChanged.connect(lambda value: command(value / self._scale))

    def set(self, value: float) -> None:
        self.setValue(round(value * self._scale))

    def configure(self, **kwargs: Any) -> None:
        if "to" in kwargs:
            self.setRange(self.minimum(), round(kwargs["to"] * self._scale))
        if "state" in kwargs:
            self.setEnabled(kwargs["state"] != "disabled")


class Text(LayoutWidget, QPlainTextEdit):
    def __init__(self, master: QWidget, *, height: int | None = None,
                 state: str = "normal", **_kwargs: Any) -> None:
        QPlainTextEdit.__init__(self, master)
        self._init_layout_widget(master)
        if height:
            self.setMinimumHeight(height * 20)
        self.setReadOnly(state == "disabled")

    def get(self, _start: str, _end: str) -> str:
        return self.toPlainText()

    def delete(self, _start: str, _end: str) -> None:
        self.clear()

    def insert(self, _index: str, text: str) -> None:
        self.setPlainText(text)

    def see(self, _index: str) -> None:
        self.moveCursor(QTextCursor.MoveOperation.End)

    def configure(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self.setReadOnly(kwargs["state"] == "disabled")


class Listbox(LayoutWidget, QListWidget):
    class _Event:
        def __init__(self, widget: QWidget) -> None:
            self.widget = widget

    def __init__(self, master: QWidget, **_kwargs: Any) -> None:
        QListWidget.__init__(self, master)
        self._init_layout_widget(master)
        self._selection_callback: Callable[[Any], Any] | None = None
        self.currentRowChanged.connect(self._selection_changed)

    def _selection_changed(self, _row: int) -> None:
        if self._selection_callback is not None:
            self._selection_callback(self._Event(self))

    def bind(self, _sequence: str, callback: Callable[[Any], Any]) -> None:
        self._selection_callback = callback

    def delete(self, first: int, last: Any) -> None:
        del last
        self.clear() if first == 0 else None

    def insert(self, _index: Any, text: str) -> None:
        self.addItem(text)

    def curselection(self) -> tuple[int, ...]:
        row = self.currentRow()
        return (row,) if row >= 0 else ()

    def selection_clear(self, _first: int, _last: Any) -> None:
        self.clearSelection()

    def selection_set(self, index: int) -> None:
        self.setCurrentRow(index)

    def configure(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self.setEnabled(kwargs["state"] != "disabled")


class Notebook(LayoutWidget, QTabWidget):
    def __init__(self, master: QWidget, **_kwargs: Any) -> None:
        QTabWidget.__init__(self, master)
        self._init_layout_widget(master)

    def add(self, widget: QWidget, *, text: str) -> None:
        self.addTab(widget, text)

    def select(self, widget: QWidget | int | None = None) -> Any:
        if widget is None:
            return self.currentWidget()
        if isinstance(widget, int):
            self.setCurrentIndex(widget)
        else:
            self.setCurrentWidget(widget)


class Dialog(LayoutWidget, QDialog):
    def __init__(self, master: QWidget | None = None) -> None:
        QDialog.__init__(self, master)
        self._init_layout_widget(master)
        self._close_callback: Callable[[], Any] | None = None

    def protocol(self, _name: str, callback: Callable[[], Any]) -> None:
        self._close_callback = callback

    def grab_set(self) -> None:
        self.setModal(True)
        self.show()

    def grab_release(self) -> None:
        self.setModal(False)

    def closeEvent(self, event: Any) -> None:
        callback, self._close_callback = self._close_callback, None
        if callback is not None:
            if getattr(callback, "__self__", None) is self and getattr(
                callback, "__name__", ""
            ) == "close":
                event.accept()
            else:
                callback()
                event.ignore()
            return
        event.accept()


class Window(LayoutWidget, QMainWindow):
    def __init__(self) -> None:
        QMainWindow.__init__(self)
        self._init_layout_widget(None)
        self._timers: dict[int, QTimer] = {}
        self._timer_ids = count(1)
        self._close_callback: Callable[[], Any] | None = None

    def after(self, milliseconds: int, callback: Callable[[], Any]) -> int:
        timer_id = next(self._timer_ids)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)

        def release_timer() -> None:
            self._timers.pop(timer_id, None)
            timer.deleteLater()

        timer.timeout.connect(release_timer)
        self._timers[timer_id] = timer
        timer.start(milliseconds)
        return timer_id

    def after_cancel(self, timer_id: int) -> None:
        timer = self._timers.pop(timer_id, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def update_idletasks(self) -> None:
        QApplication.processEvents()

    def protocol(self, _name: str, callback: Callable[[], Any]) -> None:
        self._close_callback = callback

    def closeEvent(self, event: Any) -> None:
        callback, self._close_callback = self._close_callback, None
        if callback is not None:
            callback()
        event.accept()

    def clipboard_clear(self) -> None:
        QApplication.clipboard().clear()

    def clipboard_append(self, value: str) -> None:
        QApplication.clipboard().setText(value)

def apply_app_style(widget: QWidget) -> None:
    widget.setStyleSheet(
        """
        QWidget {
            background: #0b1116;
            color: #f1f5f6;
            font-family: "Segoe UI Variable Text", "Segoe UI";
            font-size: 10pt;
        }
        QMainWindow, QDialog { background: #0b1116; }
        QFrame { background: transparent; border: 0; }
        QFrame#sidebar, QFrame#map-panel, QFrame#report-card {
            background: #151f24;
            border: 1px solid #26373d;
            border-radius: 12px;
        }
        QGroupBox, QTabWidget::pane {
            background: #151f24;
            border: 1px solid #26373d;
            border-radius: 8px;
        }
        QGroupBox {
            margin-top: 12px;
            padding: 10px 8px 8px 8px;
            color: #66c5ad;
            font-weight: 700;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 5px;
        }
        QLabel { background: transparent; }
        QLineEdit, QPlainTextEdit, QListWidget, QComboBox {
            background: #10181d;
            color: #f1f5f6;
            border: 1px solid #304147;
            border-radius: 7px;
            padding: 6px 8px;
            selection-background-color: #347565;
        }
        QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
            border: 1px solid #66c5ad;
        }
        QPushButton {
            background: #26373d;
            color: #eef4f5;
            border: 1px solid #32474d;
            border-radius: 7px;
            padding: 7px 12px;
            font-weight: 600;
        }
        QPushButton:hover {
            background: #34504f;
            border-color: #4d756f;
        }
        QPushButton:pressed { background: #24453f; }
        QPushButton:disabled {
            background: #172228;
            color: #68777c;
            border-color: #233036;
        }
        QComboBox { background: #1c2a30; }
        QComboBox::drop-down {
            border: 0;
            width: 24px;
        }
        QComboBox::down-arrow {
            width: 8px;
            height: 8px;
        }
        QComboBox QAbstractItemView {
            background: #1a272c;
            border: 1px solid #35484e;
            border-radius: 6px;
            selection-background-color: #347565;
            outline: 0;
            padding: 4px;
        }
        QListWidget { outline: 0; }
        QListWidget::item {
            border-radius: 6px;
            padding: 6px 8px;
        }
        QListWidget::item:selected { background: #2d5149; color: #ffffff; }
        QTabWidget::pane { border-top: 1px solid #26373d; }
        QTabBar::tab {
            background: transparent;
            color: #97a5aa;
            border: 0;
            border-bottom: 2px solid transparent;
            padding: 8px 12px 7px 12px;
            margin-right: 4px;
        }
        QTabBar::tab:hover { color: #dce5e7; }
        QTabBar::tab:selected {
            background: transparent;
            color: #66c5ad;
            border-bottom: 2px solid #66c5ad;
        }
        QSplitter::handle:vertical {
            background: #2a3b41;
            height: 7px;
            margin: 2px 6px;
            border-radius: 3px;
        }
        QSplitter::handle:vertical:hover { background: #66c5ad; }
        QSlider::groove:horizontal {
            height: 5px;
            background: #26383e;
            border-radius: 2px;
        }
        QSlider::handle:horizontal {
            width: 14px;
            height: 14px;
            margin: -5px 0;
            border-radius: 7px;
            background: #66c5ad;
            border: 2px solid #151f24;
        }
        QScrollArea { background: transparent; border: 0; }
        QScrollBar:vertical {
            width: 9px;
            background: #10181d;
            margin: 2px;
            border-radius: 4px;
        }
        QScrollBar::handle:vertical {
            background: #3a4b50;
            min-height: 24px;
            border-radius: 4px;
        }
        QScrollBar::handle:vertical:hover { background: #50666b; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """
    )

