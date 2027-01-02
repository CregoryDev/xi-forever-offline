package com.xiforever.game;

import android.app.Activity;
import android.content.Intent;
import android.os.Handler;
import android.view.View;
import android.widget.FrameLayout;

import com.rubymatrix.xionanything.GameActivity;
import com.xifo.servercontrol.Termux;

import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

public final class PauseTests {
    private static final String CAPABILITY = "XIFO_SOLO_LEASE_1";

    private static void check(boolean condition, String message) {
        if (!condition)
            throw new AssertionError(message);
    }

    private static final class Host implements PauseState.Host {
        final List<String> commands = new ArrayList<>();
        PauseState.Phase phase;
        boolean eligible, paused, timeout, retry, backgroundProbe;
        int opened, closed, notices;

        public boolean canManualPause() { return true; }
        public boolean canAutoPause() { return true; }
        public void setClientPaused(boolean value) { paused = value; }
        public void sendCommand(String command) { commands.add(command); }
        public void openTransport(boolean backgrounded) {
            opened++;
            backgroundProbe = backgrounded;
        }
        public void scheduleRetry(long delayMs) { retry = true; }
        public void cancelRetry() { retry = false; }
        public void armTimeout() { timeout = true; }
        public void clearTimeout() { timeout = false; }
        public void closeTransport() { closed++; }
        public void notifyUser(String message) { notices++; }

        public void render(PauseState.Phase phase, boolean eligible) {
            this.phase = phase;
            this.eligible = eligible;
        }
    }

    private static void automaticPause() {
        Host host = new Host();
        PauseState state = new PauseState(host, true);
        state.start();
        state.requestManualPause();
        state.onActivityBackgrounded();
        state.onActivityForegrounded();
        state.onReply(CAPABILITY);
        state.requestManualPause();
        state.onReply("ELIGIBLE");
        check(host.commands.isEmpty(), "quick foreground return cancels the automatic attempt");

        state.onReply("INELIGIBLE");
        state.onActivityBackgrounded();
        check(host.commands.isEmpty(), "backgrounding cannot pause an ineligible session");
        state.onReply("ELIGIBLE");
        state.onActivityBackgrounded();
        check(host.commands.equals(Arrays.asList("PAUSE")) && host.paused && host.timeout,
                "one automatic request, even when eligibility arrives late and onStop follows onPause");
        state.onReply("REFUSED");
        state.onReply("ELIGIBLE");
        state.retry();
        check(host.commands.size() == 1 && host.opened == 1 && host.closed == 1
                && !host.eligible && !host.paused && !host.timeout && host.notices == 0,
                "refusal clears the lease without an automatic retry in the same background stay");

        state.onActivityForegrounded();
        check(host.retry, "returning can probe again");
        state.retry();
        state.onReply(CAPABILITY);
        state.onReply("ELIGIBLE");
        state.onActivityBackgrounded();
        state.onActivityForegrounded();
        state.onReply("PAUSED");
        check(host.phase == PauseState.Phase.PAUSED && host.commands.size() == 2 && host.paused,
                "returning during the request still requires explicit resume");
        state.requestManualResume();
        check(host.commands.equals(Arrays.asList("PAUSE", "PAUSE", "RESUME")), "explicit resume sends one request");
        state.onTimeout();
        check(host.closed == 2 && host.notices == 1 && !host.paused && !host.eligible && !state.blocksInput(),
                "lost resume reply closes the lease and unblocks gameplay");
        state.close();
        check(!host.retry && host.phase == PauseState.Phase.CLOSED, "teardown cancels the retry");
    }

    private static void backgroundDuringResume() {
        Host host = new Host();
        PauseState state = new PauseState(host, true);
        state.start();
        state.onReply(CAPABILITY);
        state.onReply("ELIGIBLE");
        state.requestManualPause();
        state.onReply("PAUSED");
        state.requestManualResume();
        state.onActivityBackgrounded();
        state.onReply("RUNNING");
        check(host.opened == 2 && host.backgroundProbe && !host.eligible && !host.paused
                && host.commands.size() == 2, "locking during resume begins a fresh background probe");
        state.onReply(CAPABILITY);
        state.onReply("ELIGIBLE");
        check(host.commands.equals(Arrays.asList("PAUSE", "RESUME", "PAUSE")),
                "the new background stay can pause only after fresh confirmation");
        state.onClosed();
        check(!host.paused && !host.eligible && host.closed == 2, "a dead bridge releases a pending pause");
        state.close();
    }

    private static Socket bridge() throws Exception {
        Handler.runPosted();
        String[] command = Termux.command;
        check("pause-bridge".equals(command[0]) && "Player123".equals(command[4]), "local handoff reaches Termux");
        Socket peer = new Socket("127.0.0.1", Integer.parseInt(command[1]));
        peer.setSoTimeout(5000);
        send(peer, command[2]);
        return peer;
    }

    private static void send(Socket socket, String line) throws Exception {
        socket.getOutputStream().write((line + "\n").getBytes(StandardCharsets.US_ASCII));
    }

    private static BufferedReader input(Socket socket) throws Exception {
        return new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.US_ASCII));
    }

    private static void manualPause(GameActivity game) throws Exception {
        FrameLayout root = new FrameLayout(game);
        OfflinePause pause = OfflinePause.attach(game, root);
        check(pause != null, "the claimed phone game gets a pause overlay");
        FrameLayout overlay = (FrameLayout) root.getChildAt(0);
        View button = overlay.getChildAt(0);
        FrameLayout.LayoutParams placement = (FrameLayout.LayoutParams) button.getLayoutParams();
        check(placement.gravity != 0 && button.getVisibility() == View.GONE, "Pause starts hidden");
        ClientForegroundService service = new ClientForegroundService();
        try (Socket old = bridge()) {
            BufferedReader wire = input(old);
            check(Termux.command[3].equals(wire.readLine()), "the app proves it owns the connection");
            send(old, "UNSUPPORTED");
            Handler.runPosted();
            check(button.getVisibility() == View.GONE, "an older server never shows Pause");
        }
        Handler.runDelayed();

        try (Socket peer = bridge()) {
            BufferedReader wire = input(peer);
            check(Termux.command[3].equals(wire.readLine()), "the app proves it owns the new connection");
            send(peer, CAPABILITY);
            Handler.runPosted();
            check(button.getVisibility() == View.GONE, "capability alone does not show Pause");
            send(peer, "ELIGIBLE");
            Handler.runPosted();
            check(button.getVisibility() == View.VISIBLE, "capability and eligibility show Pause");
            pause.onActivityPaused();
            check(!game.cooperativePause, "auto-pause is off by default");
            pause.onActivityResumed();
            button.performClick();
            check("PAUSE".equals(wire.readLine()) && game.cooperativePause, "manual pause parks the client");
            send(peer, "PAUSED");
            Handler.runPosted();
            service.onStartCommand(game.servicesStarted.get(0), 0, 1);
            check(service.foreground.text.toString().startsWith("Gameplay paused") && !game.backgroundGameplay,
                    "the pause notification never enables continued background play");
            ((android.view.ViewGroup) overlay.getChildAt(1)).getChildAt(1).performClick();
            check("RESUME".equals(wire.readLine()), "the menu sends a manual resume");
            send(peer, "RUNNING");
            Handler.runPosted();
            check(wire.readLine() == null && !game.cooperativePause && button.getVisibility() == View.GONE,
                    "resume retires the old lease and hides Pause during a fresh eligibility check");
            check(service.foreground == null, "manual resume removes pause-only foreground coverage");
        }
        Handler.runPosted(); // Drain the old closure and the new open before using the replacement.
        try (Socket peer = bridge()) {
            BufferedReader wire = input(peer);
            check(Termux.command[3].equals(wire.readLine()), "the replacement channel opens");
            send(peer, CAPABILITY);
            send(peer, "INELIGIBLE");
            Handler.runPosted();
            Handler.runPosted();
            check(button.getVisibility() == View.GONE, "ineligible sessions remain hidden after resume");
            send(peer, "ELIGIBLE");
            Handler.runPosted();
            button.performClick();
            check("PAUSE".equals(wire.readLine()), "fresh eligibility re-enables Pause");
            send(peer, "PAUSED");
            Handler.runPosted();
            peer.shutdownOutput();
            Handler.runPosted();
            check(wire.readLine() == null && !game.cooperativePause && button.getVisibility() == View.GONE,
                    "an unexpected bridge EOF ends the lease, hides Pause and restores gameplay");
        }
        Handler.runDelayed();
        try (Socket peer = bridge()) {
            BufferedReader wire = input(peer);
            check(Termux.command[3].equals(wire.readLine()), "the client can probe again after losing the bridge");
            send(peer, CAPABILITY);
            send(peer, "ELIGIBLE");
            Handler.runPosted();
            Handler.runPosted();
            button.performClick();
            check("PAUSE".equals(wire.readLine()), "the recovered channel can pause again");
            send(peer, "PAUSED");
            Handler.runPosted();
            pause.close();
            check(wire.readLine() == null && !game.cooperativePause && !pause.blocksInput(),
                    "closing the activity releases an acknowledged lease and unblocks the client");
        }
        Handler.runPosted();
    }

    private static void installedBridge(GameActivity game, String ctl) throws Exception {
        List<String> replies = new ArrayList<>();
        try (PauseChannel channel = new PauseChannel(game, "Player123", false, new PauseChannel.Listener() {
            public void reply(PauseChannel source, String line) { replies.add(line); }
            public void closed(PauseChannel source) { replies.add("closed"); }
        })) {
            Handler.runPosted(); // PauseTermux sends the channel's actual ticket to the Termux shim.
            List<String> command = new ArrayList<>();
            command.add(ctl);
            command.addAll(Arrays.asList(Termux.command));
            Process ticket = new ProcessBuilder(command).start();
            check(ticket.waitFor(8, java.util.concurrent.TimeUnit.SECONDS) && ticket.exitValue() == 0,
                    "the installed controller accepts the Android ticket");
            Handler.runPosted();
            Handler.runPosted();
            check(replies.equals(Arrays.asList(CAPABILITY, "ELIGIBLE")), "the bridge confirms eligibility");
            channel.send("PAUSE");
            Handler.runPosted();
            check(replies.get(2).equals("PAUSED"), "the bridge acknowledges the Java pause");
            channel.send("RESUME");
            Handler.runPosted();
            check(replies.get(3).equals("RUNNING"), "the bridge acknowledges the Java resume");
        }
        Handler.runPosted();
        check(replies.get(4).equals("closed"), "closing the Android channel retires the connection");
    }

    public static void main(String[] args) throws Exception {
        automaticPause();
        backgroundDuringResume();
        Activity.assetsRoot = new File(args[1]);
        Activity.filesRoot = new File(args[0], "pause-tests");
        Files.createDirectory(Activity.filesRoot.toPath());
        Activity launcher = new Activity();
        check(!GameSession.autoPausePhone(launcher), "auto-pause preference defaults off");
        GameSession phone = GameSession.reserve(launcher, GameSession.World.PHONE);
        check(LocalWorld.pauseLogin(phone, "127.0.0.2", "Player123") == null, "only the phone bridge endpoint is allowed");
        check(LocalWorld.autoPause(phone, "Player123", true), "the phone game can opt in");
        phone.abandonLaunch(launcher);
        GameSession.World.PHONE.setBackground(launcher, true);
        phone = GameSession.reserve(launcher, GameSession.World.PHONE);
        check(!LocalWorld.autoPause(phone, "Player123", true), "continued background play takes precedence");
        phone.abandonLaunch(launcher);
        GameSession.World.PHONE.setBackground(launcher, false);
        phone = GameSession.reserve(launcher, GameSession.World.PHONE);
        GameActivity game = new GameActivity();
        game.setIntent(phone.identify(new Intent().putExtra(LocalWorld.PAUSE_LOGIN,
                LocalWorld.pauseLogin(phone, "127.0.0.1", "Player123"))));
        check(ClientForegroundService.attach(game), "the game claims its own reservation");
        manualPause(game);
        if (args.length > 2)
            installedBridge(game, args[2]);
        ClientForegroundService.detach(game);
        System.out.println("cooperative pause client checks pass");
    }
}
