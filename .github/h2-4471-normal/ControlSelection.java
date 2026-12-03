import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import org.h2.test.db.TestTriggersConstraints;

public final class ControlSelection {
    public static void main(String... args) throws Throwable {
        TestTriggersConstraints test = new TestTriggersConstraints();
        test.init();
        test.config.beforeTest();
        try {
            for (String name : new String[] {
                    "testReferentialDeleteSetDefault",
                    "testReferentialActionIsolation",
                    "testReferentialActionWithTrigger" }) {
                Method method = TestTriggersConstraints.class.getDeclaredMethod(name);
                method.setAccessible(true);
                try {
                    method.invoke(test);
                } catch (InvocationTargetException ex) {
                    throw ex.getCause();
                }
                System.out.println("PASS " + name);
            }
        } finally {
            test.config.afterTest();
        }
    }
}
