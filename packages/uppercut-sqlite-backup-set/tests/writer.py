"""Writes to a database as fast as it can until it is killed. Every transaction moves money between two accounts and
adds a row to the log, so in any whole snapshot the balances add up to 1000 and `moves` equals the length of the log."""

import random
import sqlite3
import sys

connection: sqlite3.Connection = sqlite3.connect(sys.argv[1], timeout=30, isolation_level=None)
print("ready", flush=True)
while True:
    amount: int = random.randint(-50, 50)
    connection.execute("BEGIN IMMEDIATE")
    connection.execute("UPDATE account SET balance = balance - ?, moves = moves + 1 WHERE id = 1", (amount,))
    connection.execute("INSERT INTO log(amount, note) VALUES (?, ?)", (amount, "x" * random.randint(0, 3000)))
    connection.execute("UPDATE account SET balance = balance + ?, moves = moves + 1 WHERE id = 2", (amount,))
    connection.execute("COMMIT")
