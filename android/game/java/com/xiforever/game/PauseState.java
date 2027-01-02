package com.xiforever.game;

/**
 * Deterministic state machine for solo cooperative pause (manual and automatic).
 * Enforces the single-in-flight wire command rule required by xifo_pause.py.
 */
final class PauseState {
    enum Phase { PROBING, WAITING, RUNNING, PAUSING, PAUSED, RESUMING, CLOSED }

    private static final long[] RETRY_DELAYS_MS = {1000, 3000, 8000};

    interface Host {
        boolean canManualPause();

        boolean canAutoPause();

        void setClientPaused(boolean paused);

        void sendCommand(String command);

        void openTransport(boolean backgrounded);

        void scheduleRetry(long delayMs);

        void cancelRetry();

        void armTimeout();

        void clearTimeout();

        void closeTransport();

        void notifyUser(String message);

        void render(Phase phase, boolean eligible);
    }

    private final Host host;
    private final boolean autoPauseEnabled;
    private Phase phase = Phase.PROBING;
    private boolean eligible;
    private boolean manualPause;
    private boolean backgrounded;
    private boolean automaticAttempted;
    private int retryCount;

    PauseState(Host host, boolean autoPauseEnabled) {
        this.host = host;
        this.autoPauseEnabled = autoPauseEnabled;
    }

    void start() {
        phase = Phase.PROBING;
        host.openTransport(backgrounded);
        host.armTimeout();
        render();
    }

    void retry() {
        if (phase == Phase.WAITING && !backgrounded)
            start();
    }

    boolean blocksInput() {
        return phase == Phase.PAUSING || phase == Phase.PAUSED || phase == Phase.RESUMING;
    }

    void requestManualPause() {
        if (phase == Phase.RUNNING && eligible && !backgrounded && host.canManualPause())
            beginPause(true);
    }

    void requestManualResume() {
        if (phase != Phase.PAUSED)
            return;
        phase = Phase.RESUMING;
        render();
        host.sendCommand("RESUME");
        host.armTimeout();
    }

    void onActivityBackgrounded() {
        if (backgrounded)
            return;
        backgrounded = true;
        if (phase == Phase.WAITING)
            host.cancelRetry();
        tryAutoPause();
    }

    void onActivityForegrounded() {
        boolean returned = backgrounded;
        backgrounded = false;
        automaticAttempted = false;
        if (returned && phase == Phase.WAITING) {
            retryCount = 0;
            scheduleRetry();
        }
    }

    private void tryAutoPause() {
        if (autoPauseEnabled && backgrounded && !automaticAttempted && phase == Phase.RUNNING
                && eligible && host.canAutoPause()) {
            automaticAttempted = true;
            beginPause(false);
        }
    }

    private void beginPause(boolean manual) {
        manualPause = manual;
        phase = Phase.PAUSING;
        host.setClientPaused(true);
        render();
        host.sendCommand("PAUSE");
        host.armTimeout();
    }

    private void refreshEligibility(boolean resumed) {
        // A v1 bridge sends status changes only. A fresh channel gets a new
        // status even if the same player is still eligible after the lease.
        retireTransport(Phase.WAITING);
        if (!backgrounded || resumed)
            start();
    }

    void onReply(String line) {
        if (phase == Phase.CLOSED || phase == Phase.WAITING)
            return;
        if ("ELIGIBLE".equals(line) || "INELIGIBLE".equals(line)) {
            if (phase != Phase.RUNNING)
                return;
            eligible = "ELIGIBLE".equals(line);
            if (eligible)
                retryCount = 0;
            tryAutoPause();
            if (phase == Phase.RUNNING)
                render();
            return;
        }
        if (phase == Phase.PROBING && "XIFO_SOLO_LEASE_1".equals(line)) {
            phase = Phase.RUNNING;
            host.clearTimeout();
            render();
            return;
        }
        if (phase == Phase.PAUSING && "PAUSED".equals(line)) {
            host.clearTimeout();
            phase = Phase.PAUSED;
            eligible = false;
            render();
            return;
        }
        if (phase == Phase.PAUSING && "REFUSED".equals(line)) {
            if (manualPause)
                host.notifyUser("Could not pause. Your character must be fully in the world, with one human player.");
            refreshEligibility(false);
            return;
        }
        if (phase == Phase.RESUMING && "RUNNING".equals(line)) {
            refreshEligibility(true);
            return;
        }
        onFailure();
    }

    void onTimeout() {
        onFailure();
    }

    void onClosed() {
        onFailure();
    }

    private void onFailure() {
        if (phase == Phase.CLOSED || phase == Phase.WAITING)
            return;
        if (blocksInput())
            host.notifyUser("The pause connection closed. Returning to the game.");
        retireTransport(Phase.WAITING);
        if (!backgrounded)
            scheduleRetry();
    }

    private void scheduleRetry() {
        if (retryCount < RETRY_DELAYS_MS.length)
            host.scheduleRetry(RETRY_DELAYS_MS[retryCount++]);
    }

    void close() {
        if (phase == Phase.CLOSED)
            return;
        host.cancelRetry();
        retireTransport(Phase.CLOSED);
    }

    private void retireTransport(Phase next) {
        boolean wasPaused = blocksInput();
        phase = next;
        manualPause = false;
        eligible = false;
        host.clearTimeout();
        host.closeTransport();
        if (wasPaused)
            host.setClientPaused(false);
        render();
    }

    private void render() {
        host.render(phase, eligible);
    }
}
