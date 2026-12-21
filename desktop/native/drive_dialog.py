"""Modeless native Drive settings. The local editor never waits for authorization."""

import threading
import time

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from .drive_auth import CANCELLED, Connection, DriveError


class Job(QThread):
    browser = Signal(str)

    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.cancel = threading.Event()
        self.message = ""
        self.failed = False

    def run(self):
        try:
            self.message = self.operation(self) or ""
        except DriveError as error:
            self.failed = True
            self.message = str(error)
        except Exception:  # noqa: BLE001 - never expose OS, keyring or server details
            self.failed = True
            self.message = (
                "Connection failed. Check profile storage and keyring, then retry."
            )


def label(text):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def button(text, action):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.clicked.connect(action)
    return widget


class DriveDialog(QDialog):
    def __init__(self, parent, connection):
        super().__init__(parent)
        self.connection = connection
        self.job = None
        self.pending_disconnect = False
        self.launch_failed = False
        self.setWindowTitle("CyrNava — Google Drive")
        self.setMinimumWidth(640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        self.status = label("")
        font = self.status.font()
        font.setPointSizeF(15)
        font.setBold(True)
        self.status.setFont(font)
        layout.addWidget(self.status)
        self.identity = label("")
        layout.addWidget(self.identity)
        self.feedback = label("")
        self.feedback.setMinimumHeight(40)
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        self.connect_button = button("Connect Google Drive", self.connect_drive)
        self.switch_button = button("Switch account…", self.switch)
        self.disconnect_button = button("Disconnect", self.disconnect)
        self.cancel_button = button("Cancel", self.cancel)
        for item in (
            self.connect_button,
            self.switch_button,
            self.disconnect_button,
            self.cancel_button,
        ):
            actions.addWidget(item)
        layout.addLayout(actions)

        self.advanced = button("Advanced Configuration", self.toggle_config)
        self.advanced.setCheckable(True)
        layout.addWidget(self.advanced, alignment=Qt.AlignmentFlag.AlignLeft)
        self.panel = QGroupBox("OAuth application")
        panel = QVBoxLayout(self.panel)
        self.registration = label("")
        panel.addWidget(self.registration)
        panel.addWidget(
            label(
                "Import a Desktop app JSON from Google Cloud.\n"
                "Settings stay in GNOME Keyring. Disconnect to change clients."
            )
        )
        row = QHBoxLayout()
        self.import_button = button("Import desktop client JSON…", self.choose_client)
        self.reset_button = button("Reset to default", self.reset)
        row.addWidget(self.import_button)
        row.addWidget(self.reset_button)
        panel.addLayout(row)
        self.panel.hide()
        layout.addWidget(self.panel)

        self.exports = QGroupBox("Markdown export · Saved revisions only")
        export = QVBoxLayout(self.exports)
        scopes = QHBoxLayout()
        for scope in ("Individual note", "Folder", "Entire workspace"):
            scopes.addWidget(QRadioButton(scope))
        export.addLayout(scopes)
        export.addWidget(label("Destination: My Drive / CyrNava  ·  Not configured"))
        controls = QHBoxLayout()
        for action in ("Export now", "Retry", "Open in Drive"):
            controls.addWidget(QPushButton(action))
        export.addLayout(controls)
        self.exports.setEnabled(False)
        layout.addWidget(self.exports)
        layout.addWidget(
            label("Export unavailable. No uploads. Editing and saving stay local.")
        )
        layout.addWidget(
            button("Close", self.close), alignment=Qt.AlignmentFlag.AlignRight
        )
        self.expiration = QTimer(self)
        self.expiration.timeout.connect(self.expired)
        self.expiration.start(1000)
        self.render()

    def toggle_config(self, checked):
        self.panel.setVisible(checked)
        self.adjustSize()
        QTimer.singleShot(0, self.adjustSize)

    def render(self, message="", failed=False):
        c = self.connection
        busy = self.job is not None
        saved = bool(c.grant)
        connected = bool(c.access) and c.expiry > time.monotonic()
        if busy:
            title = "Working…"
        elif connected:
            title = "Connected"
        elif saved:
            title = "Connection needs verification"
        else:
            title = "Disconnected"
        self.status.setText(title)
        self.identity.setText(c.identity if connected else "No verified account")
        if not message:
            if saved:
                message = "Check the saved account to resume access."
            elif c.custom or c.has_default():
                message = "Sign in through your browser to use Drive with CyrNava."
            else:
                message = "Import a Desktop client in Advanced Configuration to begin."
        self.feedback.setText(("Attention · " if failed else "") + message)
        self.connect_button.setText(
            "Check connection" if saved else "Connect Google Drive"
        )
        self.connect_button.setEnabled(not busy)
        self.switch_button.setEnabled(saved and not busy)
        self.disconnect_button.setEnabled(saved and not self.pending_disconnect)
        self.cancel_button.setEnabled(busy and not self.pending_disconnect)
        self.import_button.setEnabled(not saved and not busy)
        self.reset_button.setEnabled(bool(c.custom) and not saved and not busy)
        if c.custom:
            info = "Imported client ending in …" + c.mask
        elif c.has_default():
            info = "Maintainer default"
        else:
            info = "No default client installed"
        self.registration.setText(info)
        if not busy:
            self.adjustSize()

    def expired(self):
        c = self.connection
        if not self.job and c.access and c.expiry <= time.monotonic():
            c.forget()
            self.render("Session expired. Check connection to refresh access.")

    def start(self, operation, message, *, cancellable=True):
        if self.job:
            return
        self.launch_failed = False
        self.job = Job(operation, self)
        self.job.browser.connect(self.open_browser)
        self.job.finished.connect(self.finished_job)
        self.render(message)
        self.cancel_button.setEnabled(cancellable)
        self.job.start()

    @Slot(str)
    def open_browser(self, url):
        if self.job and self.sender() == self.job and not self.job.cancel.is_set():
            if not QDesktopServices.openUrl(QUrl(url)):
                self.launch_failed = True
                self.cancel()

    @Slot()
    def finished_job(self):
        job, self.job = self.job, None
        job.deleteLater()
        if self.pending_disconnect:
            self.pending_disconnect = False
            if self.connection.grant:
                self.disconnect()
                return
        if self.launch_failed:
            self.render(
                "Could not open the browser. Check system defaults and retry.",
                True,
            )
        else:
            self.render(job.message, job.failed and job.message != CANCELLED)

    def connect_drive(self):
        if self.connection.grant:
            self.start(
                lambda job: self.connection.refresh(job.cancel),
                "Verifying the saved account…",
            )
        else:
            self.sign_in(False)

    def switch(self):
        self.sign_in(True)

    def sign_in(self, switch):
        self.start(
            lambda job: self.connection.connect(
                job.browser.emit, job.cancel, switch=switch
            ),
            "Choose your Google account in the system browser. Waiting for consent…",
        )

    def disconnect(self):
        if self.job:
            self.pending_disconnect = True
            self.cancel()
            return
        self.start(
            lambda job: self.connection.disconnect(job.cancel),
            "Removing local access and revoking the grant…",
        )
        self.disconnect_button.setEnabled(False)

    def cancel(self):
        if self.job:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self.feedback.setText("Stopping…")

    def choose_client(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Google Desktop client", "", "JSON (*.json)"
        )
        if path:
            self.start(
                lambda job: self.connection.configure(path),
                "Checking client…",
                cancellable=False,
            )

    def reset(self):
        if (
            QMessageBox.question(
                self,
                "Reset OAuth application",
                "Remove the imported client and restore the maintainer default?",
                defaultButton=QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.start(
                lambda job: self.connection.configure(None),
                "Resetting application registration…",
                cancellable=False,
            )

    def done(self, result):
        self.cancel()
        super().done(result)

    def shutdown(self):
        self.cancel()
        if self.job:
            self.job.wait()
        self.connection.forget()


def show_drive(parent, profile):
    if parent.drive is None:
        try:
            parent.drive = DriveDialog(parent, Connection(profile.root))
        except (OSError, ValueError, KeyError, TypeError):
            QMessageBox.warning(
                parent, "Google Drive", "Check Drive settings and profile permissions."
            )
            return
    parent.drive.show()
    parent.drive.raise_()
    parent.drive.activateWindow()
