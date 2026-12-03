import java.io.StringReader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicReference;

import org.h2.engine.IsolationLevel;
import org.h2.test.db.TestTriggersConstraints;

public final class NormalLobChecks {
    private static final String ORIGINAL = "original:" + "0123456789abcdef".repeat(4096);
    private static final String REPLACEMENT = "replacement:" + "fedcba9876543210".repeat(4096);
    private static final String CONTROL = "control:" + "abcdefghijklmnoq".repeat(4096);
    private static final AtomicReference<Throwable> ASYNC_FAILURE = new AtomicReference<>();
    private static volatile String phase;

    public static void main(String... args) throws Exception {
        if (args.length != 2 || !(args[0].equals("cascade") || args[0].equals("trigger"))) {
            throw new IllegalArgumentException(
                    "Usage: NormalLobChecks <cascade|trigger> <READ_COMMITTED|SNAPSHOT>");
        }
        IsolationLevel isolation = IsolationLevel.valueOf(args[1]);
        if (isolation != IsolationLevel.READ_COMMITTED && isolation != IsolationLevel.SNAPSHOT) {
            throw new IllegalArgumentException("Unsupported isolation: " + isolation);
        }
        Path root = Path.of("normal-lob-checks").toAbsolutePath();
        Files.createDirectories(root);
        Path directory = Files.createDirectory(root.resolve(args[0] + "-" + isolation.name()));
        String url = "jdbc:h2:" + directory.resolve("database");
        phase = url + " starting";
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            ASYNC_FAILURE.compareAndSet(null, error);
            System.err.println("Exception in thread \"" + thread.getName() + "\" observedDuring=" + phase);
            error.printStackTrace(System.err);
        });
        Class.forName("org.h2.Driver");
        System.out.println("DATABASE " + url + " isolation=" + isolation);
        if (args[0].equals("cascade")) {
            cascade(url, isolation);
        } else {
            trigger(url, isolation);
        }
        checkAsync();
        System.out.println("PASS NormalLobChecks " + args[0] + " " + isolation.name());
    }

    private static void cascade(String url, IsolationLevel isolation) throws Exception {
        event(url, "open");
        try (Connection conn = DriverManager.getConnection(url, "sa", "")) {
            conn.setTransactionIsolation(isolation.getJdbc());
            update(conn, "CREATE TABLE P(ID INT PRIMARY KEY)");
            update(conn, "CREATE TABLE C(ID INT PRIMARY KEY, P INT DEFAULT 0 UNIQUE "
                    + "REFERENCES P(ID) ON DELETE SET DEFAULT, PAYLOAD CLOB)");
            update(conn, "CREATE TABLE G(ID INT PRIMARY KEY, P INT REFERENCES C(P) ON UPDATE CASCADE)");
            update(conn, "INSERT INTO P VALUES(0), (1), (2)");
            count(2, writeLobs(conn, "INSERT INTO C VALUES(10, 1, ?), (20, 2, ?)", ORIGINAL, CONTROL));
            update(conn, "INSERT INTO G VALUES(100, 1), (200, 2)");
            checkCascadeState(conn, false);
            conn.setAutoCommit(false);

            event(url, "cascade-and-replace-before-rollback");
            count(1, update(conn, "DELETE FROM P WHERE ID = 1"));
            count(1, writeLobs(conn, "UPDATE C SET PAYLOAD = ? WHERE ID = 10", REPLACEMENT));
            checkCascadeState(conn, true);
            conn.rollback();
            event(url, "rolled-back");
            checkCascadeState(conn, false);

            event(url, "cascade-and-replace-before-commit");
            count(1, update(conn, "DELETE FROM P WHERE ID = 1"));
            count(1, writeLobs(conn, "UPDATE C SET PAYLOAD = ? WHERE ID = 10", REPLACEMENT));
            checkCascadeState(conn, true);
            conn.commit();
            event(url, "normal-close-after-commit");
        }
        event(url, "closed-after-commit");
        checkAsync();
        event(url, "reopen");
        try (Connection conn = DriverManager.getConnection(url, "sa", "")) {
            conn.setTransactionIsolation(isolation.getJdbc());
            checkCascadeState(conn, true);
            event(url, "normal-close-after-reopen");
        }
        event(url, "closed-after-reopen");
        checkAsync();
    }

    private static void checkCascadeState(Connection conn, boolean changed) throws Exception {
        rows(conn, "SELECT ID FROM P ORDER BY ID", changed
                ? new String[][] { { "0" }, { "2" } }
                : new String[][] { { "0" }, { "1" }, { "2" } });
        rows(conn, "SELECT ID, P, PAYLOAD FROM C ORDER BY ID",
                new String[][] { { "10", changed ? "0" : "1", changed ? REPLACEMENT : ORIGINAL },
                        { "20", "2", CONTROL } });
        rows(conn, "SELECT ID, P FROM G ORDER BY ID",
                new String[][] { { "100", changed ? "0" : "1" }, { "200", "2" } });
    }

    private static void trigger(String url, IsolationLevel isolation) throws Exception {
        event(url, "open");
        try (Connection conn = DriverManager.getConnection(url, "sa", "")) {
            conn.setTransactionIsolation(isolation.getJdbc());
            update(conn, "CREATE TABLE P(ID INT PRIMARY KEY, N BIGINT)");
            update(conn, "CREATE TABLE C(ID INT PRIMARY KEY, P INT REFERENCES P(ID) ON UPDATE CASCADE)");
            update(conn, "CREATE TABLE TEST(ID INT PRIMARY KEY, PAYLOAD CLOB)");
            update(conn, "CREATE TABLE UNRELATED(ID INT PRIMARY KEY, PAYLOAD CLOB)");
            update(conn, "INSERT INTO P VALUES(1, NULL), (2, NULL)");
            update(conn, "INSERT INTO C VALUES(1, 1), (2, 2)");
            count(2, writeLobs(conn, "INSERT INTO TEST VALUES(1, ?), (2, ?)", ORIGINAL, REPLACEMENT));
            count(1, writeLobs(conn, "INSERT INTO UNRELATED VALUES(1, ?)", CONTROL));
            update(conn, "CREATE TRIGGER T AFTER UPDATE ON C FOR EACH ROW CALL '"
                    + TestTriggersConstraints.DeleteTrigger.class.getName() + "'");
            checkTriggerState(conn, false);
            conn.setAutoCommit(false);

            event(url, "trigger-delete-before-rollback");
            triggerUpdate(conn);
            checkTriggerState(conn, true);
            conn.rollback();
            event(url, "rolled-back");
            checkTriggerState(conn, false);

            event(url, "trigger-delete-before-commit");
            triggerUpdate(conn);
            checkTriggerState(conn, true);
            conn.commit();
            event(url, "normal-close-after-commit");
        }
        event(url, "closed-after-commit");
        checkAsync();
        event(url, "reopen");
        try (Connection conn = DriverManager.getConnection(url, "sa", "")) {
            conn.setTransactionIsolation(isolation.getJdbc());
            checkTriggerState(conn, true);
            event(url, "normal-close-after-reopen");
        }
        event(url, "closed-after-reopen");
        checkAsync();
    }

    private static void triggerUpdate(Connection conn) throws Exception {
        count(2, update(conn, "MERGE INTO P D USING (VALUES 1, 2) S(ID) ON D.ID = S.ID "
                + "WHEN MATCHED THEN UPDATE SET D.ID = D.ID + 10, D.N = (SELECT COUNT(*) FROM TEST)"));
    }

    private static void checkTriggerState(Connection conn, boolean changed) throws Exception {
        rows(conn, "SELECT ID, N FROM P ORDER BY ID", changed
                ? new String[][] { { "11", "2" }, { "12", "0" } }
                : new String[][] { { "1", null }, { "2", null } });
        rows(conn, "SELECT ID, P FROM C ORDER BY ID", changed
                ? new String[][] { { "1", "11" }, { "2", "12" } }
                : new String[][] { { "1", "1" }, { "2", "2" } });
        rows(conn, "SELECT ID, PAYLOAD FROM TEST ORDER BY ID", changed
                ? new String[0][]
                : new String[][] { { "1", ORIGINAL }, { "2", REPLACEMENT } });
        rows(conn, "SELECT ID, PAYLOAD FROM UNRELATED ORDER BY ID",
                new String[][] { { "1", CONTROL } });
    }

    private static int update(Connection conn, String sql) throws Exception {
        try (Statement stat = conn.createStatement()) {
            return stat.executeUpdate(sql);
        }
    }

    private static int writeLobs(Connection conn, String sql, String... values) throws Exception {
        try (PreparedStatement prep = conn.prepareStatement(sql)) {
            for (int i = 0; i < values.length; i++) {
                prep.setCharacterStream(i + 1, new StringReader(values[i]), values[i].length());
            }
            return prep.executeUpdate();
        }
    }

    private static void rows(Connection conn, String sql, String[][] expected) throws Exception {
        try (Statement stat = conn.createStatement(); ResultSet rs = stat.executeQuery(sql)) {
            int row = 0;
            while (rs.next()) {
                if (row >= expected.length || rs.getMetaData().getColumnCount() != expected[row].length) {
                    throw new AssertionError(sql + ": unexpected row or column count");
                }
                for (int column = 0; column < expected[row].length; column++) {
                    String value = rs.getString(column + 1);
                    if (!Objects.equals(expected[row][column], value)) {
                        throw new AssertionError(sql + ": row " + row + ", column " + column + " differs");
                    }
                }
                row++;
            }
            if (row != expected.length) {
                throw new AssertionError(sql + ": expected " + expected.length + " rows, got " + row);
            }
        }
    }

    private static void count(int expected, int actual) {
        if (expected != actual) {
            throw new AssertionError("Expected update count " + expected + ", got " + actual);
        }
    }

    private static void event(String url, String action) {
        phase = url + " " + action;
        System.out.println("PHASE " + phase);
    }

    private static void checkAsync() {
        Throwable failure = ASYNC_FAILURE.get();
        if (failure != null) {
            throw new AssertionError("Uncaught background exception during " + phase, failure);
        }
    }
}
