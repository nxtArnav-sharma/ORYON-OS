// Local test fixture for stdin and process lifetime. No game code.
public class Echo {
    public static void main(String[] args) {
        var scanner = new java.util.Scanner(System.in);
        while (scanner.hasNextLine()) {
            var line = scanner.nextLine();
            if (line.equals("stop")) return;
            System.out.println(line);
        }
    }
}
