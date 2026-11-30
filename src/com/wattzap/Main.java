/* This file is part of Wattzap Community Edition.
 *
 * Wattzap Community Edtion is free software: you can redistribute it and/or
 * modify it under the terms of the GNU General Public License as published
 * by the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * Wattzap Community Edition is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with Wattzap.  If not, see <http://www.gnu.org/licenses/>.
 */
package com.wattzap;

import java.awt.*;
import java.io.IOException;

import javax.swing.JOptionPane;
import javax.swing.JPanel;
import javax.swing.UIManager;
import javax.swing.UIManager.LookAndFeelInfo;
import javax.swing.WindowConstants;

import com.wattzap.model.trainer.TrainerListener;
import com.wattzap.view.training.TrainingPicker;
import com.wattzap.view.training.WorkoutProfilePanel;
import net.miginfocom.swing.MigLayout;

import org.apache.log4j.FileAppender;
import org.apache.log4j.Level;
import org.apache.log4j.LogManager;
import org.apache.log4j.Logger;
import org.apache.log4j.PatternLayout;

import com.omniscient.log4jcontrib.swingappender.SwingAppender;
import com.sun.jna.NativeLibrary;
import com.wattzap.model.UserPreferences;

import com.wattzap.view.AntOdometer;
import com.wattzap.view.ControlPanel;
import com.wattzap.view.MainFrame;
import com.wattzap.view.Map;

import com.wattzap.view.Profile;
import com.wattzap.view.VideoPlayer;

import static com.wattzap.view.VideoPlayer.MAIN_DATA_PANEL_LAYOUT;

/**
 * Main entry point
 * <p>
 * (c) 2013-2026 David George
 *
 * @author David George
 * @date 11 June 2013
 */
public class Main implements Runnable {
    private static final Logger logger = LogManager.getLogger("Main");
    private final static UserPreferences userPrefs = UserPreferences.INSTANCE;


    public static void main(String[] args) {
        // Debug
        Level level = setLogLevel();
        // hard coded for debugging, not important, normally libvlc is found on
        // lib path
        NativeLibrary.addSearchPath("libvlc", ".");
        // configure the appender
        String PATTERN = "%r [%t] %p %c %x %m%n";
        String logFile = userPrefs.getWD() + "/logfile.txt";
        FileAppender fileAppender;
        try {
            fileAppender = new FileAppender(new PatternLayout(PATTERN), logFile);
            fileAppender.setThreshold(level);
            fileAppender.activateOptions();
            // add appender to any Logger (here is root)
            Logger.getRootLogger().addAppender(fileAppender);
        } catch (IOException e1) {
            e1.printStackTrace();
        } // create appender


        for (String s : args) {
            if ("-R".equals(s)) {
                UserPreferences.INSTANCE.factoryReset();
            }
        }

        // Turn on Debug window
        if (userPrefs.isDebug()) {
            SwingAppender appender = new SwingAppender(); // create appender
            // configure the appender

            appender.setLayout(new PatternLayout(PATTERN));
            appender.setThreshold(level);
            appender.activateOptions();
            // add appender to any Logger (here is root)
            Logger.getRootLogger().addAppender(appender);
        }

        logger.info("Setting log level => " + level.toString());
        logger.info("Database Version " + userPrefs.getDBVersion());
        try {
            for (LookAndFeelInfo info : UIManager.getInstalledLookAndFeels()) {
                if ("Nimbus".equals(info.getName())) {
                    UIManager.setLookAndFeel(info.getClassName());
                    break;
                }
            }

            EventQueue.invokeLater(new Main());
        } catch (Exception e) {
            // catch everything and log
            logger.error(e.getLocalizedMessage());
            userPrefs.shutDown();
        }
    }

    @Override
    public void run() {
        TrainerListener trainerListener;
        MainFrame frame = new MainFrame();

        frame.setBounds(userPrefs.getMainBounds());

        // we should make port a parameter
        trainerListener = new TrainerListener(28773);
        trainerListener.start();

        AntOdometer odo = new AntOdometer();
        WorkoutProfilePanel workout = new WorkoutProfilePanel();

        JPanel bottomPanel = new JPanel(new BorderLayout());
        bottomPanel.setBackground(Color.BLACK);
        bottomPanel.add(workout, BorderLayout.CENTER);
        bottomPanel.add(odo, BorderLayout.SOUTH);

        VideoPlayer videoPlayer = new VideoPlayer(frame, bottomPanel);

        try {
            videoPlayer.init();
        } catch (Exception e) {
            JOptionPane.showMessageDialog(frame, e.getMessage(),
                    userPrefs.getString("warning"),
                    JOptionPane.INFORMATION_MESSAGE);
            logger.info(e.getMessage());

            videoPlayer = null;
        }

        //MigLayout layout = new MigLayout("center", "[]10px[]", "");

        MigLayout layout = new MigLayout(
                "fill, insets 5",
                "[grow, fill]5px[grow, fill]",
                "[260px!]5px[grow, fill]5px[]5px[]"
        );
        Container contentPane = frame.getContentPane();
        contentPane.setBackground(Color.BLACK);
        contentPane.setLayout(layout);

        // create view
        new Map(frame);
        Profile profile = new Profile();
        profile.setVisible(false);

        // Menu Bar
        new MenuBar(frame, workout);

        frame.add(profile, "cell 0 0, grow");

        // by default add to telemetry frame
        frame.add(bottomPanel, MAIN_DATA_PANEL_LAYOUT);

        ControlPanel cp = new ControlPanel();
        frame.add(cp, "cell 0 3");

        frame.setDefaultCloseOperation(WindowConstants.DO_NOTHING_ON_CLOSE);
        frame.setVisible(true);
    }

    private static Level setLogLevel() {
        final String LOGGER_PREFIX = "log4j.logger.";

        for (String propertyName : System.getProperties().stringPropertyNames()) {
            if (propertyName.startsWith(LOGGER_PREFIX)) {
                String loggerName = propertyName.substring(LOGGER_PREFIX
                        .length());
                String levelName = System.getProperty(propertyName, "");
                Level level = Level.toLevel(levelName); // defaults to DEBUG
                if (!"".equals(levelName)
                        && !levelName.toUpperCase().equals(level.toString())) {
                    logger.error("Skipping unrecognized log4j log level "
                            + levelName + ": -D" + propertyName + "="
                            + levelName);
                    continue;
                }
                return level;

            }
        }
        return Level.ERROR;
    }
}
