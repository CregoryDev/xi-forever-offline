package android.os;

import java.util.ArrayDeque;
import java.util.Queue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

public final class Handler {
    private static final Queue<Runnable> delayed = new ArrayDeque<>();
    private static final BlockingQueue<Runnable> posted = new LinkedBlockingQueue<>();

    public Handler(Looper looper) {
    }

    public boolean postDelayed(Runnable action, long delayMillis) {
        delayed.add(action);
        return true;
    }

    public boolean post(Runnable action) {
        return posted.add(action);
    }

    public static void runPosted() throws InterruptedException {
        Runnable action = posted.poll(5, TimeUnit.SECONDS);
        if (action == null)
            throw new AssertionError("No callback posted to the activity");
        action.run();
    }

    public void removeCallbacks(Runnable action) {
        delayed.remove(action);
    }

    public static void runDelayed() {
        Runnable action = delayed.poll();
        if (action != null)
            action.run();
    }
}
