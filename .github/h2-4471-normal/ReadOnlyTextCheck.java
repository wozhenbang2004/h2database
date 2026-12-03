import java.nio.file.Paths;
import org.h2.build.code.CheckTextFiles;

public final class ReadOnlyTextCheck {
    public static void main(String... args) throws Exception {
        if (args.length != 1) {
            throw new IllegalArgumentException("Expected one source file");
        }
        new CheckTextFiles().checkOrFixFile(Paths.get(args[0]), false, true);
    }
}
