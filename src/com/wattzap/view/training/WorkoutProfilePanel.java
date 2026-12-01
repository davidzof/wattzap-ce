package com.wattzap.view.training;

import com.wattzap.controller.MessageBus;
import com.wattzap.controller.MessageCallback;
import com.wattzap.controller.Messages;
import com.wattzap.model.UserPreferences;
import com.wattzap.model.dto.Telemetry;
import com.wattzap.model.dto.TrainingData;
import com.wattzap.model.dto.TrainingItem;
import org.apache.log4j.LogManager;
import org.apache.log4j.Logger;

import javax.swing.*;
import java.awt.*;
import java.io.*;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Workout profile view for time-based TRN/ZWO and distance-based PWR training.
 * Maintains training-item transitions synchronously for trainer control.
 * Swing rendering is dispatched separately onto the EDT.
 * TrainingItem.getTime() holds cumulative end time for time-based workouts.
 */
public final class WorkoutProfilePanel extends JPanel implements MessageCallback {
    private static final long serialVersionUID = 1L;

    private static final Color BACKGROUND = new Color(11, 17, 23);
    private static final Color MUTED = new Color(170, 182, 193);
    private static final Color TEXT = new Color(239, 243, 246);
    private static final Color MARKER = new Color(255, 99, 91);
    private static final int LEFT = 50;
    private static final int RIGHT = 16;
    private static final int TOP = 66;
    private static final int BOTTOM = 31;

    public enum Axis { TIME, DISTANCE }

    private record Block(double start, double end, int watts,
                         String description, String guidance) {}

    private List<Block> blocks = List.of();
    private Axis axis = Axis.TIME;
    private double totalPosition; // milliseconds or metres depending on axis
    private double currentPosition;
    private int ftpWatts = 200;
    private String workoutName = "Workout";

    // Elapsed workout time, excluding paused periods. Telemetry.getTime()
    // is used only within a running segment, not across a pause.
    private long completedMillis;
    private long segmentStartTime = -1;
    private long lastTelemetryTime = -1;
    private boolean paused;
    private ArrayList<Telemetry> data;
    ObjectOutputStream oos = null;
    private final UserPreferences userPrefs = UserPreferences.INSTANCE;
    Iterator<TrainingItem> training;
    TrainingData trainingData;
    TrainingItem current;

    private static Logger logger = LogManager.getLogger("WorkoutProfilePanel");

    private void resetWorkoutClock() {
        completedMillis = 0;
        segmentStartTime = -1;
        lastTelemetryTime = -1;
        paused = false;
    }

    public WorkoutProfilePanel() {

        setBackground(BACKGROUND);
        setOpaque(true);
        setPreferredSize(new Dimension(840, 172));
        setMinimumSize(new Dimension(300, 115));
        setVisible(false); // No blank graph when no training is loaded.
        MessageBus.INSTANCE.register(Messages.TRAINING, this);
        MessageBus.INSTANCE.register(Messages.TELEMETRY, this);
        MessageBus.INSTANCE.register(Messages.START, this);
        MessageBus.INSTANCE.register(Messages.STOP, this);
        MessageBus.INSTANCE.register(Messages.STARTPOS, this);
        MessageBus.INSTANCE.register(Messages.CLOSE, this);
    }


    /**
     * Build a workout profile.
     * TIME: TrainingItem time is the cumulative end time.
     * DISTANCE: TrainingItem distance is the start of the interval.
     */
    public void setTrainingData(TrainingData trainingData) {
        if (!SwingUtilities.isEventDispatchThread()) {
            SwingUtilities.invokeLater(() -> setTrainingData(trainingData));
            return;
        }

        if (trainingData == null || trainingData.getTraining() == null
                || trainingData.getTraining().isEmpty()) {
            clearWorkout();
            return;
        }

        List<TrainingItem> items =
                new ArrayList<>(trainingData.getTraining());

        Axis nextAxis = items.get(0).getTime() > 0
                ? Axis.TIME : Axis.DISTANCE;

        List<Block> next = new ArrayList<>();
        double endPosition = 0;

        if (nextAxis == Axis.TIME) {
            // TRN/ZWO: each item ends at its cumulative time.
            double start = 0;

            for (TrainingItem item : items) {
                double end = item.getTime();

                if (end <= start || !Double.isFinite(end)) {
                    continue;
                }

                String description = item.getDescription() == null
                        ? "" : item.getDescription();
                String guidance = item.getPowerMsg()
                        + item.getHRMsg() + item.getCadenceMsg();

                next.add(new Block(start, end, item.getPower(),
                        description, guidance));
                start = end;
            }

            endPosition = start;

        } else {
            // PWR: each item starts at its specified distance.
            // The next item's distance marks the end of this block.
            for (int i = 0; i < items.size() - 1; i++) {
                TrainingItem item = items.get(i);

                double start = item.getDistanceMeters();
                double end = items.get(i + 1).getDistanceMeters();

                if (!Double.isFinite(start) || !Double.isFinite(end)
                        || end <= start) {
                    continue;
                }

                String description = item.getDescription() == null
                        ? "" : item.getDescription();
                String guidance = item.getPowerMsg()
                        + item.getHRMsg() + item.getCadenceMsg();

                next.add(new Block(start, end, item.getPower(),
                        description, guidance));
                endPosition = end;
            }
        }

        axis = nextAxis;
        // Workout clock is reset synchronously by TRAINING, not on the EDT.
        blocks = List.copyOf(next);
        totalPosition = endPosition;
        currentPosition = 0;
        ftpWatts = Math.max(1, UserPreferences.INSTANCE.getMaxPower());
        workoutName = trainingData.getName() == null
                ? "Workout" : trainingData.getName();

        setVisible(!blocks.isEmpty());
        revalidate();
        repaint();
    }

    public Axis getAxis() {
        return axis;
    }

    /** Update the marker for a TRN/ZWO workout (elapsed workout milliseconds). */
    public void setElapsedMillis(long milliseconds) {
        setPosition(Axis.TIME, milliseconds);
    }

    /** Update the marker for a PWR workout (cumulative route distance in metres). */
    public void setDistanceMeters(double metres) {
        setPosition(Axis.DISTANCE, metres);
    }

    private void setPosition(Axis expectedAxis, double position) {
        if (!SwingUtilities.isEventDispatchThread()) {
            SwingUtilities.invokeLater(() -> setPosition(expectedAxis, position));
            return;
        }
        if (axis != expectedAxis || blocks.isEmpty() || !Double.isFinite(position)) return;
        currentPosition = Math.max(0, Math.min(totalPosition, position));
        repaint();
    }

    public void clearWorkout() {
        if (!SwingUtilities.isEventDispatchThread()) {
            SwingUtilities.invokeLater(this::clearWorkout);
            return;
        }
        blocks = List.of();
        resetWorkoutClock();
        currentPosition = totalPosition = 0;
        setVisible(false);
        revalidate();
        repaint();
    }

    private Block currentBlock() {
        for (Block b : blocks) {
            if (currentPosition < b.end()) return b;
        }
        return blocks.isEmpty() ? null : blocks.get(blocks.size() - 1);
    }

    @Override
    protected void paintComponent(Graphics original) {
        super.paintComponent(original);

        Graphics2D g = (Graphics2D) original.create();
        try {
            g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
            g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON);
            int w = getWidth(), h = getHeight();
            int left = LEFT, right = Math.max(left + 1, w - RIGHT);
            int top = TOP, bottom = Math.max(top + 10, h - BOTTOM);
            int plotWidth = right - left, plotHeight = bottom - top;

            Block current = currentBlock();
            g.setFont(getFont().deriveFont(Font.BOLD, 13f));
            g.setColor(TEXT);
            String description = current == null || current.description().isBlank()
                    ? workoutName : current.description();
            drawTrimmed(g, description, 13, 22, Math.max(60, w - 205));

            g.setFont(getFont().deriveFont(Font.PLAIN, 11f));
            g.setColor(MUTED);
            if (current != null) {
                String guidance = "Target " + current.watts() + " W" + current.guidance();
                drawTrimmed(g, guidance, 13, 40, Math.max(60, w - 205));
            }
            String clock = formatPosition(currentPosition) + " / " + formatPosition(totalPosition);
            g.setColor(TEXT);
            g.drawString(clock, right - g.getFontMetrics().stringWidth(clock), 22);
            g.setColor(MUTED);
            String remaining = formatPosition(totalPosition - currentPosition) + " left";
            g.drawString(remaining, right - g.getFontMetrics().stringWidth(remaining), 40);
            if (totalPosition <= 0) return;

            int maxPower = Math.max(100, ftpWatts);
            for (Block b : blocks) maxPower = Math.max(maxPower, b.watts());
            maxPower = (int) (Math.ceil(maxPower * 1.10 / 50.0) * 50);
            int tick = maxPower <= 300 ? 50 : 100;
            g.setFont(getFont().deriveFont(Font.PLAIN, 10f));
            for (int watts = 0; watts <= maxPower; watts += tick) {
                int yy = bottom - (int) Math.round(watts / (double) maxPower * plotHeight);
                g.setColor(new Color(46, 58, 68));
                g.drawLine(left, yy, right, yy);
                g.setColor(MUTED);
                String label = watts + "";
                g.drawString(label, left - 7 - g.getFontMetrics().stringWidth(label), yy + 4);
            }
            Shape oldClip = g.getClip();
            g.setClip(left, top, plotWidth + 1, plotHeight + 1);
            for (Block b : blocks) {
                int x1 = left + (int) Math.round(b.start() / totalPosition * plotWidth);
                int x2 = left + (int) Math.round(b.end() / totalPosition * plotWidth);
                int yy = bottom - (int) Math.round(b.watts() / (double) maxPower * plotHeight);
                g.setColor(zoneColor(b.watts() / (double) ftpWatts * 100));
                g.fillRect(x1, yy, Math.max(1, x2 - x1), bottom - yy);
                if (x1 > left) {
                    g.setColor(new Color(11, 17, 23, 110));
                    g.drawLine(x1, yy, x1, bottom);
                }
            }
            int markerX = left + (int) Math.round(currentPosition / totalPosition * plotWidth);
            g.setColor(new Color(7, 11, 16, 90));
            g.fillRect(left, top, Math.max(0, markerX - left), plotHeight);
            g.setColor(MARKER);
            g.setStroke(new BasicStroke(2f));
            g.drawLine(markerX, top, markerX, bottom);
            g.fillOval(markerX - 4, top - 4, 8, 8);
            g.setClip(oldClip);

            g.setColor(MUTED);
            // About 4-6 major ticks. Use nice increments for either axis.
            double tickStep = axis == Axis.TIME
                    ? chooseTimeTick(totalPosition)
                    : chooseDistanceTick(totalPosition);
            for (double at = 0; at < totalPosition; at += tickStep) {
                String label = formatPosition(at);
                int xx = left + (int) Math.round(at / totalPosition * plotWidth);
                g.drawString(label, xx, h - 10);
            }
            String endText = formatPosition(totalPosition);
            g.drawString(endText, right - g.getFontMetrics().stringWidth(endText), h - 10);
        } finally {
            g.dispose();
        }
    }

    private void drawTrimmed(Graphics2D g, String text, int x, int y, int maxWidth) {
        FontMetrics fm = g.getFontMetrics();
        if (fm.stringWidth(text) > maxWidth) {
            while (!text.isEmpty() && fm.stringWidth(text + "…") > maxWidth)
                text = text.substring(0, text.length() - 1);
            text += "…";
        }
        g.drawString(text, x, y);
    }

    private String formatPosition(double position) {
        if (axis == Axis.DISTANCE) {
            return String.format(java.util.Locale.ROOT, "%.1f km", position / 1000.0);
        }
        return formatTime((long) position);
    }

    private static double chooseDistanceTick(double totalMetres) {
        double targetKm = totalMetres / 1000.0 / 5.0;
        for (double km : new double[] {0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100}) {
            if (km >= targetKm) return km * 1000;
        }
        return 200000;
    }

    private static double chooseTimeTick(double totalMillis) {
        double target = totalMillis / 5.0;
        for (long ms : new long[] {60000, 120000, 300000, 600000, 1200000,
                1800000, 3600000, 7200000}) {
            if (ms >= target) return ms;
        }
        return 14400000;
    }

    private static String formatTime(long ms) {
        long sec = Math.max(0, ms / 1000);
        return String.format("%d:%02d", sec / 60, sec % 60);
    }

    private static Color zoneColor(double pct) {
        if (pct < 56) return new Color(91, 154, 202);
        if (pct < 76) return new Color(80, 175, 144);
        if (pct < 91) return new Color(231, 185, 85);
        if (pct <= 105) return new Color(224, 143, 70);
        return new Color(216, 84, 76);
    }

    /**
     * State changes and TRAININGITEM delivery MUST be synchronous.
     * In particular, TrainerListener sends its FTMS target after delivering
     * TELEMETRY to the message bus, so do not defer item selection to the EDT.
     * Only Swing visual updates are queued to the EDT.
     */
    @Override
    public synchronized void callback(Messages message, Object value) {
        switch (message) {
            case TRAINING:
                trainingData = (TrainingData) value;
                resetWorkoutClock();
                training = null;
                current = null;
                if (trainingData != null && trainingData.getTraining() != null
                        && !trainingData.getTraining().isEmpty()) {
                    training = trainingData.getTraining().iterator();
                    current = training.next();
                    publishTrainingItem();
                }
                // Only the graph construction and Swing updates go on the EDT.
                setTrainingData(trainingData);
                break;

            case START:
                if (paused) {
                    paused = false;
                    segmentStartTime = -1;
                    lastTelemetryTime = -1;
                }
                // Repeat the current item in case a listener was initialised
                // after TRAINING, as the legacy TrainingDisplay did.
                publishTrainingItem();
                openJournal();
                break;

            case STOP:
                if (!paused) {
                    if (segmentStartTime >= 0 && lastTelemetryTime >= segmentStartTime) {
                        completedMillis += lastTelemetryTime - segmentStartTime;
                    }
                    segmentStartTime = -1;
                    lastTelemetryTime = -1;
                    paused = true;
                }
                break;

            case STARTPOS:
                // STARTPOS values are kilometres, TrainingData expects metres.
                // TrainingData.getNext() is forward-only: seeking backwards
                // requires a separate change to TrainingData.
                if (trainingData != null && current != null && current.getTime() == 0) {
                    current = trainingData.getNext(((Number) value).doubleValue() * 1000.0);
                    publishTrainingItem();
                }
                break;

            case TELEMETRY:
                if (trainingData == null || current == null || paused) break;
                Telemetry t = (Telemetry) value;
                long now = t.getTime();
                if (now <= lastTelemetryTime) break;

                // Preserve elapsed workout time across pause/resume.
                if (segmentStartTime < 0) segmentStartTime = now;
                long elapsed = completedMillis + Math.max(0, now - segmentStartTime);
                lastTelemetryTime = now; // For BOTH time and distance workouts.

                if (current.getTime() > 0) {
                    // TRN/ZWO: cumulative end-time boundaries. Catch up if
                    // telemetry skips over more than one short interval.
                    while (training != null && training.hasNext()
                            && elapsed > current.getTime()) {
                        current = training.next();
                        publishTrainingItem();
                        Toolkit.getDefaultToolkit().beep();
                    }
                    setElapsedMillis(elapsed);
                } else {
                    // PWR: distance-based interval START positions.
                    if (trainingData.isNext(t.getDistanceMeters())) {
                        current = trainingData.getNext(t.getDistanceMeters());
                        publishTrainingItem();
                        Toolkit.getDefaultToolkit().beep();
                    }
                    setDistanceMeters(t.getDistanceMeters());
                }
                add(t);
                break;

            case CLOSE:
                closeJournal();
                data = null;
                trainingData = null;
                training = null;
                current = null;
                resetWorkoutClock();
                clearWorkout();
                break;

            default:
                break;
        }
    }

    private void publishTrainingItem() {
        if (current != null) {
            MessageBus.INSTANCE.send(Messages.TRAININGITEM, current);
        }
    }

    private void openJournal() {
        if (oos != null) return;
        try {
            // When recovering a ride, rewrite the valid recovered samples
            // rather than appending a second Java serialisation header.
            if (data == null) data = new ArrayList<>();
            oos = new ObjectOutputStream(new FileOutputStream(
                    userPrefs.getWD() + "/journal.ser", false));
            for (Telemetry sample : data) oos.writeObject(sample);
            oos.flush();
        } catch (IOException e) {
            logger.error("Can't create journal file", e);
            closeJournal();
        }
    }

    private void closeJournal() {
        if (oos == null) return;
        try {
            oos.close();
        } catch (IOException e) {
            logger.error("Can't close journal file", e);
        } finally {
            oos = null;
        }
    }

    /** Store at most one telemetry sample per second in the ride journal. */
    private void add(Telemetry source) {
        if (data == null) return;
        Telemetry sample = new Telemetry(source);
        if (!data.isEmpty() && sample.getTime() <= data.get(data.size() - 1).getTime() + 1000)
            return;

        data.add(sample);
        if (oos != null) {
            try {
                oos.writeObject(sample);
            } catch (IOException e) {
                logger.error("Can't write telemetry data to journal", e);
            }
        }
    }

    public void loadJournal() {
        ArrayList<Telemetry> restored = new ArrayList<>();
        try (ObjectInputStream input = new ObjectInputStream(new FileInputStream(
                userPrefs.getWD() + "/journal.ser"))) {
            while (true) restored.add((Telemetry) input.readObject());
        } catch (EOFException e) {
            logger.info("Journal file read " + restored.size() + " records");
        } catch (IOException | ClassNotFoundException e) {
            logger.error("Cannot read journal file at position " + restored.size(), e);
        }
        synchronized (this) {
            closeJournal();
            data = restored;
        }
        SwingUtilities.invokeLater(() -> JOptionPane.showMessageDialog(
                this, "Recovered " + restored.size() + " records", "Info",
                JOptionPane.INFORMATION_MESSAGE));
        if (!restored.isEmpty()) {
            MessageBus.INSTANCE.send(Messages.STARTPOS,
                    restored.get(restored.size() - 1).getDistanceKM());
        }
        // The journal is reopened (and rewritten correctly) on START.
    }

    public ArrayList<Telemetry> getData() {
        return data;
    }
}
