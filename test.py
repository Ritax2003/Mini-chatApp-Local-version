import sys
import sqlite3
from typing import List, Tuple

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from PyQt5.QtCore import pyqtSignal, QTimer
import html

# ============================================================
# SQLite Backend
# ============================================================
class ChatBackend:
    """
    Simple SQLite-based backend to store users and messages.
    """

    def __init__(self, db_path: str = "chat_app.db"):
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self) -> None:
        cur = self.conn.cursor()

        # Users table
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password TEXT NOT NULL
            )
            """
        )

        # Messages table
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender TEXT NOT NULL,
                receiver TEXT NOT NULL,
                text TEXT NOT NULL,
                ts DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (sender) REFERENCES users(username),
                FOREIGN KEY (receiver) REFERENCES users(username)
            )
            """
        )

        self.conn.commit()

    # ------------------ User operations ------------------ #
    def register_user(self, username: str, password: str) -> None:
        username = username.strip()
        password = password.strip()

        if not username or not password:
            raise ValueError("Username and password cannot be empty.")

        cur = self.conn.cursor()
        cur.execute("SELECT 1 FROM users WHERE username = ?", (username,))
        if cur.fetchone():
            raise ValueError("Username already exists.")

        cur.execute(
            "INSERT INTO users (username, password) VALUES (?, ?)",
            (username, password),
        )
        self.conn.commit()

    def authenticate(self, username: str, password: str) -> bool:
        cur = self.conn.cursor()
        cur.execute(
            "SELECT 1 FROM users WHERE username = ? AND password = ?",
            (username.strip(), password.strip()),
        )
        return cur.fetchone() is not None

    def search_users(self, query: str, exclude_username: str | None = None) -> List[str]:
        query = f"%{query.strip().lower()}%"
        cur = self.conn.cursor()

        if exclude_username:
            cur.execute(
                """
                SELECT username FROM users
                WHERE LOWER(username) LIKE ?
                  AND username != ?
                ORDER BY username
                """,
                (query, exclude_username),
            )
        else:
            cur.execute(
                """
                SELECT username FROM users
                WHERE LOWER(username) LIKE ?
                ORDER BY username
                """,
                (query,),
            )

        return [row["username"] for row in cur.fetchall()]

    # ----------------- Message operations ---------------- #
    def send_message(self, sender: str, receiver: str, text: str) -> None:
        text = text.strip()
        if not text:
            return

        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO messages (sender, receiver, text)
            VALUES (?, ?, ?)
            """,
            (sender, receiver, text),
        )
        self.conn.commit()

    def get_conversation(self, user1: str, user2: str) -> List[Tuple[str, str]]:
        """
        Returns a list of (sender, text) ordered by message id.
        """
        cur = self.conn.cursor()
        cur.execute(
            """
            SELECT sender, text
            FROM messages
            WHERE (sender = ? AND receiver = ?)
               OR (sender = ? AND receiver = ?)
            ORDER BY id ASC
            """,
            (user1, user2, user2, user1),
        )
        rows = cur.fetchall()
        return [(row["sender"], row["text"]) for row in rows]

    def __del__(self):
        try:
            self.conn.close()
        except Exception:
            pass


# ============================================================
# Login / Register Page
# ============================================================
class LoginPage(QWidget):
    """
    Login & registration screen.
    Emits logged_in(username) on successful login.
    """

    logged_in = pyqtSignal(str)

    def __init__(self, backend: ChatBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout()

        title = QLabel("Mini chatApp")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Username
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Username")
        layout.addWidget(self.username_edit)

        # Password
        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText("Password")
        self.password_edit.setEchoMode(QLineEdit.Password)
        layout.addWidget(self.password_edit)

        # Buttons
        btn_layout = QHBoxLayout()
        self.login_btn = QPushButton("Login")
        self.register_btn = QPushButton("Register")
        btn_layout.addWidget(self.login_btn)
        btn_layout.addWidget(self.register_btn)
        layout.addLayout(btn_layout)

        self.setLayout(layout)

        # Connect signals
        self.login_btn.clicked.connect(self.handle_login)
        self.register_btn.clicked.connect(self.handle_register)

    # ------------------ Slots ------------------ #
    def handle_login(self) -> None:
        username = self.username_edit.text().strip()
        password = self.password_edit.text().strip()

        if self.backend.authenticate(username, password):
            self.logged_in.emit(username)
        else:
            QMessageBox.warning(self, "Login Failed", "Invalid username or password.")

    def handle_register(self) -> None:
        username = self.username_edit.text().strip()
        password = self.password_edit.text().strip()

        try:
            self.backend.register_user(username, password)
        except ValueError as e:
            QMessageBox.warning(self, "Registration Error", str(e))
            return

        QMessageBox.information(self, "Success", "Account created! You can login now.")


# ============================================================
# Chat Page
# ============================================================
class ChatPage(QWidget):
    """
    Main chat UI after login.
    Shows search, user list, chat history, and message input.
    Emits logged_out() when user clicks Logout.
    Messages:
      - Current user messages on the RIGHT (green-ish bubble)
      - Other user messages on the LEFT (white bubble)
    """

    logged_out = pyqtSignal()

    def __init__(self, backend: ChatBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.current_user: str | None = None
        self.current_friend: str | None = None

        # For auto-refresh
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(1000)  # 1000 ms = 1 second
        self.refresh_timer.timeout.connect(self.refresh_conversation)

        self._build_ui()

    def _build_ui(self) -> None:
        main_layout = QVBoxLayout()

        # Top bar: user info + Logout
        top_layout = QHBoxLayout()
        self.user_label = QLabel("Logged in as: -")
        self.user_label.setStyleSheet("font-weight: bold;")
        self.logout_btn = QPushButton("Logout")

        top_layout.addWidget(self.user_label)
        top_layout.addStretch()
        top_layout.addWidget(self.logout_btn)

        main_layout.addLayout(top_layout)

        # Search bar
        search_layout = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search users by name...")
        self.search_btn = QPushButton("Search")
        search_layout.addWidget(self.search_edit)
        search_layout.addWidget(self.search_btn)

        main_layout.addLayout(search_layout)

        # Middle area: left = user list, right = chat
        middle_layout = QHBoxLayout()

        # User list
        self.user_list = QListWidget()
        middle_layout.addWidget(self.user_list, 1)

        # Chat area
        chat_layout = QVBoxLayout()

        self.chat_with_label = QLabel("Chat with: -")
        chat_layout.addWidget(self.chat_with_label)

        self.chat_history = QTextEdit()
        self.chat_history.setReadOnly(True)
        chat_layout.addWidget(self.chat_history, 1)

        # Message input
        input_layout = QHBoxLayout()
        self.message_edit = QLineEdit()
        self.message_edit.setPlaceholderText("Type a message...")
        self.send_btn = QPushButton("Send")
        input_layout.addWidget(self.message_edit, 1)
        input_layout.addWidget(self.send_btn)

        chat_layout.addLayout(input_layout)

        middle_layout.addLayout(chat_layout, 2)
        main_layout.addLayout(middle_layout)

        self.setLayout(main_layout)

        # Connect signals
        self.logout_btn.clicked.connect(self.handle_logout)
        self.search_btn.clicked.connect(self.do_search)
        self.user_list.itemClicked.connect(self.select_friend)
        self.send_btn.clicked.connect(self.send_message)
        # Send on Enter key
        self.message_edit.returnPressed.connect(self.send_message)

    # ------------------ Public API ------------------ #
    def set_current_user(self, username: str) -> None:
        self.current_user = username
        self.user_label.setText(f"Logged in as: {username}")
        self.chat_with_label.setText("Chat with: -")
        self.chat_history.clear()
        self.user_list.clear()
        self.search_edit.clear()
        self.current_friend = None
        self.refresh_timer.stop()

    # ------------------ Slots ------------------ #
    def handle_logout(self) -> None:
        self.current_user = None
        self.current_friend = None
        self.chat_history.clear()
        self.user_list.clear()
        self.user_label.setText("Logged in as: -")
        self.chat_with_label.setText("Chat with: -")
        self.refresh_timer.stop()
        self.logged_out.emit()

    def do_search(self) -> None:
        if not self.current_user:
            return
        query = self.search_edit.text()
        results = self.backend.search_users(query, exclude_username=self.current_user)
        self.user_list.clear()
        for user in results:
            self.user_list.addItem(user)

    def select_friend(self, item) -> None:
        friend = item.text()
        self.current_friend = friend
        self.chat_with_label.setText(f"Chat with: {friend}")
        self.load_conversation()
        # Start auto-refresh only when a friend is selected
        self.refresh_timer.start()

    def refresh_conversation(self) -> None:
        """
        Called automatically by QTimer every second.
        Reloads the conversation if a friend is selected.
        """
        if self.current_user and self.current_friend:
            self.load_conversation()

    def load_conversation(self) -> None:
        """
        Load conversation from DB and render bubbles:
        - current user on right (green bubble)
        - others on left (white bubble)
        """
        if not self.current_user or not self.current_friend:
            return

        conv = self.backend.get_conversation(self.current_user, self.current_friend)

        html_lines: list[str] = []

        for sender, text in conv:
            safe_text = html.escape(text)
            safe_sender = html.escape(sender)

            if sender == self.current_user:
                # Right side – your message
                bubble = f"""
                <div style="text-align: right; margin: 4px 0;">
                    <span style="
                        background-color: #dcf8c6;
                        padding: 6px 10px;
                        border-radius: 8px;
                        display: inline-block;
                        max-width: 70%;
                    ">{safe_text}</span>
                </div>
                """
            else:
                # Left side – other user
                bubble = f"""
                <div style="text-align: left; margin: 4px 0;">
                    <span style="
                        background-color: #ffffff;
                        padding: 6px 10px;
                        border-radius: 8px;
                        display: inline-block;
                        border: 1px solid #dddddd;
                        max-width: 70%;
                    "><b>{safe_sender}</b>: {safe_text}</span>
                </div>
                """

            html_lines.append(bubble)

        full_html = "<html><body style='font-family: Arial; font-size: 12pt;'>" + "".join(
            html_lines
        ) + "</body></html>"

        self.chat_history.setHtml(full_html)

        # Scroll to bottom
        cursor = self.chat_history.textCursor()
        cursor.movePosition(cursor.End)
        self.chat_history.setTextCursor(cursor)

    def send_message(self) -> None:
        if not self.current_user:
            QMessageBox.warning(self, "Error", "You are not logged in.")
            return
        if not self.current_friend:
            QMessageBox.warning(self, "Error", "Select a user to chat with.")
            return

        text = self.message_edit.text().strip()
        if not text:
            return

        # Save to DB
        self.backend.send_message(self.current_user, self.current_friend, text)
        # Clear input
        self.message_edit.clear()
        # Immediately refresh conversation so you see your message
        self.load_conversation()

# ============================================================
# Main Window
# ============================================================
class MainWindow(QMainWindow):
    """
    Main window hosting the stacked LoginPage and ChatPage.
    """

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Mini WhatsApp (PyQt5 + SQLite)")

        # Shared backend instance
        self.backend = ChatBackend()

        # Create pages
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.login_page = LoginPage(self.backend)
        self.chat_page = ChatPage(self.backend)

        self.stack.addWidget(self.login_page)
        self.stack.addWidget(self.chat_page)

        # Connect page signals
        self.login_page.logged_in.connect(self.on_logged_in)
        self.chat_page.logged_out.connect(self.on_logged_out)

    # ------------------ Slots ------------------ #
    def on_logged_in(self, username: str) -> None:
        self.chat_page.set_current_user(username)
        self.stack.setCurrentWidget(self.chat_page)

    def on_logged_out(self) -> None:
        self.stack.setCurrentWidget(self.login_page)


# ============================================================
# Application entry point
# ============================================================
def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.resize(900, 600)
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
