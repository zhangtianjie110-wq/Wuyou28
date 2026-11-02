"""Qt local-socket single-instance guard for desktop launches."""

from __future__ import annotations

import hashlib

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstance(QObject):
    """Keep one GUI owner and notify it when a second launch is attempted."""

    activation_requested = Signal()

    def __init__(self, application_name: str, parent: QObject | None = None):
        super().__init__(parent)
        digest = hashlib.sha256(str(application_name).encode("utf-8")).hexdigest()[:16]
        self.server_name = f"wuyou28-{digest}"
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self._on_connection)
        self._owner = False
        self._activation_pending = False
        self.handoff_confirmed = False

    def acquire(self) -> bool:
        """Return True for the owner process, False after notifying the owner."""
        self.handoff_confirmed = False
        probe = QLocalSocket(self)
        probe.connectToServer(self.server_name)
        if probe.waitForConnected(250):
            self.handoff_confirmed = True
            probe.disconnectFromServer()
            return False
        if self.server.listen(self.server_name):
            self._owner = True
            return True
        QLocalServer.removeServer(self.server_name)
        if self.server.listen(self.server_name):
            self._owner = True
            return True
        probe = QLocalSocket(self)
        probe.connectToServer(self.server_name)
        if probe.waitForConnected(250):
            self.handoff_confirmed = True
            probe.disconnectFromServer()
            return False
        return False

    def _on_connection(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if socket is not None:
                socket.disconnectFromServer()
                socket.deleteLater()
        self._activation_pending = True
        self.activation_requested.emit()

    def consume_pending_activation(self) -> bool:
        pending = self._activation_pending
        self._activation_pending = False
        return pending

    def release(self) -> None:
        if not self._owner:
            return
        self._owner = False
        self.server.close()
        QLocalServer.removeServer(self.server_name)


__all__ = ["SingleInstance"]
