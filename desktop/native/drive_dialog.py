"""Modeless native Drive settings. The local editor never waits for authorization."""

import threading
import time

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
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
from .drive_export import DAMAGED, ROOT, ROOT_NAME, Export, Manifest


class Job(QThread):
    progress = Signal(str)
    browser = Signal(str)

    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.export_kind = ""
        self.result = None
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
                "Export stopped. Check local storage and retry."
                if self.export_kind
                else "Connection failed. Check profile storage and keyring, then retry."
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
    def __init__(self, parent, connection, profile=None, backend=None):
        super().__init__(parent)
        self.connection = connection
        self.profile = profile
        self.backend = backend
        self.scope = ""
        self.export_grant = None
        self.plan = None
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
        settings = QHBoxLayout()
        settings.addWidget(self.advanced)
        self.forget_button = button("Forget local account…", self.forget_account)
        settings.addWidget(self.forget_button)
        settings.addStretch()
        layout.addLayout(settings)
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
        self.scopes = {}
        scopes = QHBoxLayout()
        for code, title in (
            ("note", "Individual note"),
            ("folder", "Folder"),
            ("workspace", "Entire workspace"),
        ):
            option = QRadioButton(title)
            self.scopes[code] = option
            option.clicked.connect(lambda checked, k=code: self.choose_scope(k))
            scopes.addWidget(option)
        export.addLayout(scopes)
        self.items = QComboBox()
        self.items.setMinimumContentsLength(28)
        self.items.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.items.currentIndexChanged.connect(self.clear_preview)
        self.items.hide()
        export.addWidget(self.items)
        self.destination = label("")
        export.addWidget(self.destination)
        self.preview_text = label("Choose a scope to preview saved revisions.")
        export.addWidget(self.preview_text)
        controls = QHBoxLayout()
        self.preview_button = button("Preview", self.preview)
        self.run_button = button("Export now…", self.confirm)
        self.retry_button = button("Retry", self.retry)
        self.open_button = button("Open in Drive", self.open_destination)
        self.recover_button = button("Recover mappings…", self.recover)
        for control in (
            self.preview_button,
            self.run_button,
            self.retry_button,
            self.open_button,
            self.recover_button,
        ):
            controls.addWidget(control)
        export.addLayout(controls)
        layout.addWidget(self.exports)
        self.export_status = label("No export in progress.")
        self.export_status.setMinimumHeight(38)
        self.last_export = label("")
        layout.addWidget(self.export_status)
        layout.addWidget(self.last_export)
        layout.addWidget(label("Deleting a local note leaves its Drive copy intact."))
        layout.addWidget(
            button("Close", self.close), alignment=Qt.AlignmentFlag.AlignRight
        )
        self.expiration = QTimer(self)
        self.expiration.timeout.connect(self.expired)
        self.expiration.start(1000)
        self.render()

    def clear_preview(self):
        self.plan = None
        self.run_button.setEnabled(False)
        self.preview_button.setEnabled(
            self.scope == "workspace" or self.items.currentIndex() >= 0
        )
        self.preview_text.setText(
            "Preview this selection before exporting."
            if self.scope
            else "Choose a scope to preview saved revisions."
        )

    def export_controls(self, connected):
        c = self.connection
        if self.export_grant != c.grant:
            self.export_grant = c.grant
            self.items.clear()
            self.items.hide()
            for option in self.scopes.values():
                option.setAutoExclusive(False)
                option.setChecked(False)
                option.setAutoExclusive(True)
            self.scope = ""
            self.clear_preview()
            self.retry_button.setEnabled(False)
            self.export_status.setText("No export in progress.")
        self.exports.setEnabled(bool(self.backend and connected and not self.job))
        self.folder_id = ""
        self.last_export.setText("Last successful export · None recorded")
        self.destination.setText("Destination · Private My Drive / " + ROOT_NAME)
        self.recover_button.hide()
        if self.backend and c.grant and not self.job:
            try:
                state = Manifest(self.profile, c.grant)
                state.read()
                if any(not record["version"] for record in state.objects.values()) and (
                    self.export_status.text() == "No export in progress."
                ):
                    self.export_status.setText(
                        "Interrupted export. Preview the affected scope to resume."
                    )
                if state.last:
                    self.last_export.setText(
                        "Last successful export · "
                        + state.last.replace("T", " ").replace("+00:00", " UTC")
                    )
                if state.objects.get(ROOT, {}).get("version"):
                    self.folder_id = state.destination
            except DriveError:
                self.export_status.setText(DAMAGED)
                self.recover_button.show()
                self.run_button.setEnabled(False)
        self.open_button.setEnabled(bool(self.folder_id))

    def open_destination(self):
        if self.folder_id and self.export_grant == self.connection.grant:
            if not QDesktopServices.openUrl(
                QUrl("https://drive.google.com/drive/folders/" + self.folder_id)
            ):
                self.export_status.setText("Could not open Drive. Check your browser.")

    def export_job(self, kind, operation, message):
        if self.job or not self.backend:
            return
        try:
            exporter = Export(self.profile, self.backend, self.connection)
        except DriveError as error:
            self.export_status.setText(str(error))
            return

        def work(job):
            job.result = operation(exporter, job)
            return job.result if isinstance(job.result, str) else ""

        self.export_status.setText(message)
        self.start(work, "Drive account verified.", export_kind=kind)

    @Slot(str)
    def progress(self, message):
        if self.job and self.sender() == self.job:
            self.export_status.setText(message)

    def choose_scope(self, scope):
        self.scope = scope
        self.items.clear()
        self.items.setVisible(scope != "workspace")
        self.clear_preview()
        self.retry_button.setEnabled(False)
        if scope != "workspace":
            self.export_job(
                "choices",
                lambda e, j: e.choices(scope, j.cancel),
                "Reading saved items…",
            )

    def preview(self):
        scope, identifier = self.scope, self.items.currentData()
        self.clear_preview()
        self.export_job(
            "preview",
            lambda e, j: e.preview(scope, identifier, j.cancel),
            "Checking saved revisions and references…",
        )

    def retry(self):
        if self.scope != "workspace" and self.items.currentIndex() < 0:
            self.choose_scope(self.scope)
        else:
            self.preview()

    def ask(self, title, text):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def confirm(self):
        plan = self.plan
        if plan and self.ask(
            "Confirm Google Drive export",
            plan.describe()
            + "\n\nAccount: "
            + self.connection.identity
            + "\nDestination: My Drive / "
            + ROOT_NAME
            + "\n\nCreate new files and verify existing copies?"
            + (
                " Saved revisions marked for update "
                "will replace the same Markdown files. "
                "Detected remote edits are blocked. "
                "Avoid editing in Drive during export. "
                "A simultaneous edit could be overwritten."
                if plan.updates
                else ""
            ),
        ):
            # A modal confirmation runs a nested Qt event loop.
            if self.plan is not plan or self.job:
                return
            self.export_job(
                "run",
                lambda e, j: e.run(
                    plan, j.cancel, j.progress.emit, confirm_updates=True
                ),
                "Checking destination…",
            )

    def recover(self):
        if self.ask(
            "Recover mappings",
            "Verify the original object IDs and contents in Drive and rebuild "
            "local mappings? This does not upload or change files.",
        ):
            self.export_job(
                "recover", lambda e, j: e.recover(j.cancel), "Checking original IDs…"
            )

    def export_finished(self, job):
        self.clear_preview()
        self.retry_button.setEnabled(bool(job.failed and self.scope))
        if not job.failed and job.export_kind == "choices":
            for title, key in job.result:
                self.items.addItem(title, key)
            self.items.setCurrentIndex(-1)
            self.items.setPlaceholderText(
                "Choose a saved item…" if job.result else "No items"
            )
            self.export_status.setText("Choose an item, then preview.")
        elif not job.failed and job.export_kind == "preview":
            self.plan = job.result
            self.preview_text.setText(self.plan.describe())
            self.run_button.setEnabled(bool(self.plan.notes or self.plan.folders))
            self.export_status.setText("Preview ready. No uploads yet.")
        elif not job.failed:
            self.export_status.setText(job.message)
        self.render(
            "Drive account verified."
            if self.connection.access
            else "Check your connection to continue."
        )
        if job.failed:
            # Keep the specific recovery failure over the generic state warning.
            self.export_status.setText(job.message)
        if job.message == DAMAGED:
            self.recover_button.show()
        self.adjustSize()

    def toggle_config(self, checked):
        self.panel.setVisible(checked)
        self.adjustSize()
        QTimer.singleShot(0, self.adjustSize)

    def render(self, message="", failed=False):
        c = self.connection
        busy = self.job is not None
        saved = bool(c.grant)
        connected = bool(c.access) and c.expiry > time.monotonic()
        if busy and not self.job.export_kind:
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
        self.forget_button.setVisible(saved and not connected and not busy)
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
        self.export_controls(connected)
        if not busy:
            self.adjustSize()

    def expired(self):
        c = self.connection
        if not self.job and c.access and c.expiry <= time.monotonic():
            c.forget()
            self.render("Session expired. Check connection to refresh access.")

    def start(self, operation, message, *, cancellable=True, export_kind=""):
        if self.job:
            return
        self.launch_failed = False
        self.job = Job(operation, self)
        self.job.export_kind = export_kind
        self.job.progress.connect(self.progress)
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
        if job.export_kind:
            self.export_finished(job)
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

    def forget_account(self):
        if self.job or not self.connection.grant:
            return
        if self.ask(
            "Forget local Google account?",
            "Clear this profile’s account association only?\n\n"
            "This will not revoke Google access or remove keyring items. "
            "Drive files, export mappings and the OAuth client will be kept. "
            "Remove access separately in Google Account → Connections.",
        ):
            self.start(
                lambda job: self.connection.forget_account(),
                "Clearing local association…",
                cancellable=False,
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


def show_drive(parent, profile, backend=None):
    if parent.drive is None:
        try:
            parent.drive = DriveDialog(
                parent, Connection(profile.root), profile, backend
            )
        except (OSError, ValueError, KeyError, TypeError):
            QMessageBox.warning(
                parent, "Google Drive", "Check Drive settings and profile permissions."
            )
            return
    parent.drive.show()
    parent.drive.raise_()
    parent.drive.activateWindow()
