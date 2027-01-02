#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#
# SPDX-License-Identifier: GPL-3.0
#
# GNU Radio Python Flow Graph
# Title: eclpysz7_fm_radio_sc16
# GNU Radio version: 3.10.9.2

from PyQt5 import Qt
from gnuradio import qtgui
from PyQt5 import QtCore
from PyQt5.QtCore import QObject, pyqtSlot
from gnuradio import analog
from gnuradio import audio
from gnuradio import blocks
from gnuradio import digital
from gnuradio import filter
from gnuradio import eng_notation
from gnuradio.filter import firdes
from gnuradio import gr
from gnuradio.fft import window
import sys
import signal
from PyQt5 import Qt
from argparse import ArgumentParser
from gnuradio.eng_arg import eng_float, intx
import eclpysz7_fm_radio_sc16_epy_block_0 as epy_block_0  # embedded python block
import eclpysz7_fm_radio_sc16_epy_block_1 as epy_block_1  # embedded python block
import eclpysz7_fm_radio_sc16_helpers as helpers  # embedded python module
import eclypse_z7_udp_sc16
import sip



class eclpysz7_fm_radio_sc16(gr.top_block, Qt.QWidget):

    def __init__(self):
        gr.top_block.__init__(self, "eclpysz7_fm_radio_sc16", catch_exceptions=True)
        Qt.QWidget.__init__(self)
        self.setWindowTitle("eclpysz7_fm_radio_sc16")
        qtgui.util.check_set_qss()
        try:
            self.setWindowIcon(Qt.QIcon.fromTheme('gnuradio-grc'))
        except BaseException as exc:
            print(f"Qt GUI: Could not set Icon: {str(exc)}", file=sys.stderr)
        self.top_scroll_layout = Qt.QVBoxLayout()
        self.setLayout(self.top_scroll_layout)
        self.top_scroll = Qt.QScrollArea()
        self.top_scroll.setFrameStyle(Qt.QFrame.NoFrame)
        self.top_scroll_layout.addWidget(self.top_scroll)
        self.top_scroll.setWidgetResizable(True)
        self.top_widget = Qt.QWidget()
        self.top_scroll.setWidget(self.top_widget)
        self.top_layout = Qt.QVBoxLayout(self.top_widget)
        self.top_grid_layout = Qt.QGridLayout()
        self.top_layout.addLayout(self.top_grid_layout)

        self.settings = Qt.QSettings("GNU Radio", "eclpysz7_fm_radio_sc16")

        try:
            geometry = self.settings.value("geometry")
            if geometry:
                self.restoreGeometry(geometry)
        except BaseException as exc:
            print(f"Qt GUI: Could not restore geometry: {str(exc)}", file=sys.stderr)

        ##################################################
        # Variables
        ##################################################
        self.base_samp_rate = base_samp_rate = 122.88e6
        self.nyquist = nyquist = base_samp_rate / 2
        self.freq_selected = freq_selected = 95.9e6
        self.nyquist_zone = nyquist_zone = int(freq_selected // nyquist) + 1
        self.fir_decimation_factor = fir_decimation_factor = 5/6
        self.cic_decimation = cic_decimation = 512
        self.working_samp_rate = working_samp_rate = 200e3
        self.samp_rate = samp_rate = (base_samp_rate/cic_decimation)*fir_decimation_factor
        self.rrc_taps = rrc_taps = firdes.root_raised_cosine(1.0, 19000,19000/8, 1.0, 151)
        self.freq = freq = helpers.get_base_freqeuncy(nyquist_zone, freq_selected, nyquist)
        self.chan_width = chan_width = 200e3
        self.volume = volume = 5
        self.transition_width = transition_width = chan_width/10
        self.sync_loop_bw = sync_loop_bw = 0.005
        self.rrc_taps_manchester = rrc_taps_manchester = [rrc_taps[n] - rrc_taps[n+8] for n in range(len(rrc_taps)-8)]
        self.rds_band_pass_filter_taps = rds_band_pass_filter_taps = firdes.complex_band_pass(3.0, working_samp_rate, 54e3, 60e3, 1e3, window.WIN_BLACKMAN, 6.76)
        self.loop_bw = loop_bw = 0.025
        self.digital_gain = digital_gain = 1
        self.ch2_post_fir_shift = ch2_post_fir_shift = 4
        self.ch1_post_fir_shift = ch1_post_fir_shift = 4
        self.bpsk = bpsk = digital.constellation_bpsk().base()
        self.bpsk.set_npwr(1.0)
        self.band_pass_filter_19kHz_taps = band_pass_filter_19kHz_taps = firdes.complex_band_pass(3, working_samp_rate, -19.8e3, -18.2e3, 200, window.WIN_BLACKMAN, 6.76)
        self.Possible_Frequencies = Possible_Frequencies = {"Zone 1" : helpers.get_freqeuncy(1, freq, nyquist)/(1e6), "Zone 2" : helpers.get_freqeuncy(2, freq, nyquist)/(1e6), "Zone 3" : helpers.get_freqeuncy(3, freq, nyquist)/(1e6), "Zone 4" : helpers.get_freqeuncy(4, freq, nyquist)/(1e6), "Zone 5" : helpers.get_freqeuncy(5, freq, nyquist)/(1e6), "Zone 6" : helpers.get_freqeuncy(6, freq, nyquist)/(1e6), "Zone 7" : helpers.get_freqeuncy(7, freq, nyquist)/(1e6), "Zone 8" : helpers.get_freqeuncy(8, freq, nyquist)/(1e6)}
        self.Nyquist_Zone = Nyquist_Zone = nyquist_zone
        self.Current_Sample_Rate = Current_Sample_Rate = samp_rate
        self.Base_freq = Base_freq = freq

        ##################################################
        # Blocks
        ##################################################

        self._volume_range = qtgui.Range(0, 11, 1, 5, 200)
        self._volume_win = qtgui.RangeWidget(self._volume_range, self.set_volume, "Volume", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_grid_layout.addWidget(self._volume_win, 1, 1, 1, 5)
        for r in range(1, 2):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(1, 6):
            self.top_grid_layout.setColumnStretch(c, 1)
        self._sync_loop_bw_range = qtgui.Range(0.0001, 1, 0.0001, 0.005, 200)
        self._sync_loop_bw_win = qtgui.RangeWidget(self._sync_loop_bw_range, self.set_sync_loop_bw, "'sync_loop_bw'", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_grid_layout.addWidget(self._sync_loop_bw_win, 17, 0, 1, 4)
        for r in range(17, 18):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(0, 4):
            self.top_grid_layout.setColumnStretch(c, 1)
        self._loop_bw_range = qtgui.Range(0.00001, 1, 0.00001, 0.025, 200)
        self._loop_bw_win = qtgui.RangeWidget(self._loop_bw_range, self.set_loop_bw, "Loop Bandwidth", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_grid_layout.addWidget(self._loop_bw_win, 17, 8, 1, 4)
        for r in range(17, 18):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(8, 12):
            self.top_grid_layout.setColumnStretch(c, 1)
        self._digital_gain_range = qtgui.Range(0, 11, 0.1, 1, 200)
        self._digital_gain_win = qtgui.RangeWidget(self._digital_gain_range, self.set_digital_gain, "Digital Gain", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_grid_layout.addWidget(self._digital_gain_win, 2, 1, 1, 5)
        for r in range(2, 3):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(1, 6):
            self.top_grid_layout.setColumnStretch(c, 1)
        # Create the options list
        self._cic_decimation_options = [4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048]
        # Create the labels list
        self._cic_decimation_labels = ['4', '8', '16', '32', '64', '128', '256', '512', '1024', '2048']
        # Create the combo box
        self._cic_decimation_tool_bar = Qt.QToolBar(self)
        self._cic_decimation_tool_bar.addWidget(Qt.QLabel("CIC Decimation Factor" + ": "))
        self._cic_decimation_combo_box = Qt.QComboBox()
        self._cic_decimation_tool_bar.addWidget(self._cic_decimation_combo_box)
        for _label in self._cic_decimation_labels: self._cic_decimation_combo_box.addItem(_label)
        self._cic_decimation_callback = lambda i: Qt.QMetaObject.invokeMethod(self._cic_decimation_combo_box, "setCurrentIndex", Qt.Q_ARG("int", self._cic_decimation_options.index(i)))
        self._cic_decimation_callback(self.cic_decimation)
        self._cic_decimation_combo_box.currentIndexChanged.connect(
            lambda i: self.set_cic_decimation(self._cic_decimation_options[i]))
        # Create the radio buttons
        self.top_grid_layout.addWidget(self._cic_decimation_tool_bar, 0, 6, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(6, 7):
            self.top_grid_layout.setColumnStretch(c, 1)
        # Create the options list
        self._ch2_post_fir_shift_options = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
        # Create the labels list
        self._ch2_post_fir_shift_labels = ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12']
        # Create the combo box
        self._ch2_post_fir_shift_tool_bar = Qt.QToolBar(self)
        self._ch2_post_fir_shift_tool_bar.addWidget(Qt.QLabel("Ch2 Post FIR Shift" + ": "))
        self._ch2_post_fir_shift_combo_box = Qt.QComboBox()
        self._ch2_post_fir_shift_tool_bar.addWidget(self._ch2_post_fir_shift_combo_box)
        for _label in self._ch2_post_fir_shift_labels: self._ch2_post_fir_shift_combo_box.addItem(_label)
        self._ch2_post_fir_shift_callback = lambda i: Qt.QMetaObject.invokeMethod(self._ch2_post_fir_shift_combo_box, "setCurrentIndex", Qt.Q_ARG("int", self._ch2_post_fir_shift_options.index(i)))
        self._ch2_post_fir_shift_callback(self.ch2_post_fir_shift)
        self._ch2_post_fir_shift_combo_box.currentIndexChanged.connect(
            lambda i: self.set_ch2_post_fir_shift(self._ch2_post_fir_shift_options[i]))
        # Create the radio buttons
        self.top_grid_layout.addWidget(self._ch2_post_fir_shift_tool_bar, 0, 8, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(8, 9):
            self.top_grid_layout.setColumnStretch(c, 1)
        # Create the options list
        self._ch1_post_fir_shift_options = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
        # Create the labels list
        self._ch1_post_fir_shift_labels = ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12']
        # Create the combo box
        self._ch1_post_fir_shift_tool_bar = Qt.QToolBar(self)
        self._ch1_post_fir_shift_tool_bar.addWidget(Qt.QLabel("Ch1 Post FIR Shift" + ": "))
        self._ch1_post_fir_shift_combo_box = Qt.QComboBox()
        self._ch1_post_fir_shift_tool_bar.addWidget(self._ch1_post_fir_shift_combo_box)
        for _label in self._ch1_post_fir_shift_labels: self._ch1_post_fir_shift_combo_box.addItem(_label)
        self._ch1_post_fir_shift_callback = lambda i: Qt.QMetaObject.invokeMethod(self._ch1_post_fir_shift_combo_box, "setCurrentIndex", Qt.Q_ARG("int", self._ch1_post_fir_shift_options.index(i)))
        self._ch1_post_fir_shift_callback(self.ch1_post_fir_shift)
        self._ch1_post_fir_shift_combo_box.currentIndexChanged.connect(
            lambda i: self.set_ch1_post_fir_shift(self._ch1_post_fir_shift_options[i]))
        # Create the radio buttons
        self.top_grid_layout.addWidget(self._ch1_post_fir_shift_tool_bar, 0, 7, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(7, 8):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.rational_resampler_xxx_1 = filter.rational_resampler_ccf(
                interpolation=19,
                decimation=(int(working_samp_rate / 10e3)),
                taps=[],
                fractional_bw=0)
        self.rational_resampler_xxx_0 = filter.rational_resampler_fff(
                interpolation=32,
                decimation=(int(working_samp_rate/1000)),
                taps=[],
                fractional_bw=0)
        self.qtgui_time_sink_x_2 = qtgui.time_sink_f(
            1024, #size
            19e3, #samp_rate
            'Error Signal, Tinst, Tavg', #name
            3, #number of inputs
            None # parent
        )
        self.qtgui_time_sink_x_2.set_update_time(0.10)
        self.qtgui_time_sink_x_2.set_y_axis(-1, 1)

        self.qtgui_time_sink_x_2.set_y_label('Amplitude', "")

        self.qtgui_time_sink_x_2.enable_tags(True)
        self.qtgui_time_sink_x_2.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, 0, "")
        self.qtgui_time_sink_x_2.enable_autoscale(False)
        self.qtgui_time_sink_x_2.enable_grid(True)
        self.qtgui_time_sink_x_2.enable_axis_labels(True)
        self.qtgui_time_sink_x_2.enable_control_panel(True)
        self.qtgui_time_sink_x_2.enable_stem_plot(False)


        labels = ['Error', 'T_inst', 'T_avg', 'Signal 4', 'Signal 5',
            'Signal 6', 'Signal 7', 'Signal 8', 'Signal 9', 'Signal 10']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ['blue', 'red', 'green', 'black', 'cyan',
            'magenta', 'yellow', 'dark red', 'dark green', 'dark blue']
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]
        styles = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        markers = [-1, -1, -1, -1, -1,
            -1, -1, -1, -1, -1]


        for i in range(3):
            if len(labels[i]) == 0:
                self.qtgui_time_sink_x_2.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_time_sink_x_2.set_line_label(i, labels[i])
            self.qtgui_time_sink_x_2.set_line_width(i, widths[i])
            self.qtgui_time_sink_x_2.set_line_color(i, colors[i])
            self.qtgui_time_sink_x_2.set_line_style(i, styles[i])
            self.qtgui_time_sink_x_2.set_line_marker(i, markers[i])
            self.qtgui_time_sink_x_2.set_line_alpha(i, alphas[i])

        self._qtgui_time_sink_x_2_win = sip.wrapinstance(self.qtgui_time_sink_x_2.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_time_sink_x_2_win, 18, 0, 1, 7)
        for r in range(18, 19):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(0, 7):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_time_sink_x_1 = qtgui.time_sink_c(
            4096, #size
            samp_rate, #samp_rate
            "Raw RF Input", #name
            1, #number of inputs
            None # parent
        )
        self.qtgui_time_sink_x_1.set_update_time(0.10)
        self.qtgui_time_sink_x_1.set_y_axis(-1, 1)

        self.qtgui_time_sink_x_1.set_y_label('Amplitude', "")

        self.qtgui_time_sink_x_1.enable_tags(True)
        self.qtgui_time_sink_x_1.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, 0, "")
        self.qtgui_time_sink_x_1.enable_autoscale(True)
        self.qtgui_time_sink_x_1.enable_grid(True)
        self.qtgui_time_sink_x_1.enable_axis_labels(True)
        self.qtgui_time_sink_x_1.enable_control_panel(True)
        self.qtgui_time_sink_x_1.enable_stem_plot(False)


        labels = ['Signal 1', 'Signal 2', 'Signal 3', 'Signal 4', 'Signal 5',
            'Signal 6', 'Signal 7', 'Signal 8', 'Signal 9', 'Signal 10']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ['blue', 'red', 'green', 'black', 'cyan',
            'magenta', 'yellow', 'dark red', 'dark green', 'dark blue']
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]
        styles = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        markers = [-1, -1, -1, -1, -1,
            -1, -1, -1, -1, -1]


        for i in range(2):
            if len(labels[i]) == 0:
                if (i % 2 == 0):
                    self.qtgui_time_sink_x_1.set_line_label(i, "Re{{Data {0}}}".format(i/2))
                else:
                    self.qtgui_time_sink_x_1.set_line_label(i, "Im{{Data {0}}}".format(i/2))
            else:
                self.qtgui_time_sink_x_1.set_line_label(i, labels[i])
            self.qtgui_time_sink_x_1.set_line_width(i, widths[i])
            self.qtgui_time_sink_x_1.set_line_color(i, colors[i])
            self.qtgui_time_sink_x_1.set_line_style(i, styles[i])
            self.qtgui_time_sink_x_1.set_line_marker(i, markers[i])
            self.qtgui_time_sink_x_1.set_line_alpha(i, alphas[i])

        self._qtgui_time_sink_x_1_win = sip.wrapinstance(self.qtgui_time_sink_x_1.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_time_sink_x_1_win, 5, 0, 6, 7)
        for r in range(5, 11):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(0, 7):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_time_sink_x_0_1 = qtgui.time_sink_f(
            2048, #size
            19e3, #samp_rate
            "Decoded RDS Bitstream", #name
            1, #number of inputs
            None # parent
        )
        self.qtgui_time_sink_x_0_1.set_update_time(0.10)
        self.qtgui_time_sink_x_0_1.set_y_axis(-1, 1)

        self.qtgui_time_sink_x_0_1.set_y_label('Amplitude', "")

        self.qtgui_time_sink_x_0_1.enable_tags(True)
        self.qtgui_time_sink_x_0_1.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, 0, "")
        self.qtgui_time_sink_x_0_1.enable_autoscale(True)
        self.qtgui_time_sink_x_0_1.enable_grid(True)
        self.qtgui_time_sink_x_0_1.enable_axis_labels(True)
        self.qtgui_time_sink_x_0_1.enable_control_panel(True)
        self.qtgui_time_sink_x_0_1.enable_stem_plot(False)


        labels = ['Signal 1', 'Signal 2', 'Signal 3', 'Signal 4', 'Signal 5',
            'Signal 6', 'Signal 7', 'Signal 8', 'Signal 9', 'Signal 10']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ['blue', 'red', 'green', 'black', 'cyan',
            'magenta', 'yellow', 'dark red', 'dark green', 'dark blue']
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]
        styles = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        markers = [-1, -1, -1, -1, -1,
            -1, -1, -1, -1, -1]


        for i in range(1):
            if len(labels[i]) == 0:
                self.qtgui_time_sink_x_0_1.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_time_sink_x_0_1.set_line_label(i, labels[i])
            self.qtgui_time_sink_x_0_1.set_line_width(i, widths[i])
            self.qtgui_time_sink_x_0_1.set_line_color(i, colors[i])
            self.qtgui_time_sink_x_0_1.set_line_style(i, styles[i])
            self.qtgui_time_sink_x_0_1.set_line_marker(i, markers[i])
            self.qtgui_time_sink_x_0_1.set_line_alpha(i, alphas[i])

        self._qtgui_time_sink_x_0_1_win = sip.wrapinstance(self.qtgui_time_sink_x_0_1.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_time_sink_x_0_1_win, 23, 8, 6, 6)
        for r in range(23, 29):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(8, 14):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_time_sink_x_0_0 = qtgui.time_sink_f(
            1024, #size
            19e3, #samp_rate
            'Phase, Frequency and Error Signal', #name
            3, #number of inputs
            None # parent
        )
        self.qtgui_time_sink_x_0_0.set_update_time(0.10)
        self.qtgui_time_sink_x_0_0.set_y_axis(-1, 2*3.1415926)

        self.qtgui_time_sink_x_0_0.set_y_label('Amplitude', "")

        self.qtgui_time_sink_x_0_0.enable_tags(True)
        self.qtgui_time_sink_x_0_0.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, 0, "")
        self.qtgui_time_sink_x_0_0.enable_autoscale(True)
        self.qtgui_time_sink_x_0_0.enable_grid(True)
        self.qtgui_time_sink_x_0_0.enable_axis_labels(True)
        self.qtgui_time_sink_x_0_0.enable_control_panel(True)
        self.qtgui_time_sink_x_0_0.enable_stem_plot(False)


        labels = ['Frequency', 'Phase', 'Error', 'Signal 4', 'Signal 5',
            'Signal 6', 'Signal 7', 'Signal 8', 'Signal 9', 'Signal 10']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ['blue', 'red', 'green', 'black', 'cyan',
            'magenta', 'yellow', 'dark red', 'dark green', 'dark blue']
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]
        styles = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        markers = [-1, -1, -1, -1, -1,
            -1, -1, -1, -1, -1]


        for i in range(3):
            if len(labels[i]) == 0:
                self.qtgui_time_sink_x_0_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_time_sink_x_0_0.set_line_label(i, labels[i])
            self.qtgui_time_sink_x_0_0.set_line_width(i, widths[i])
            self.qtgui_time_sink_x_0_0.set_line_color(i, colors[i])
            self.qtgui_time_sink_x_0_0.set_line_style(i, styles[i])
            self.qtgui_time_sink_x_0_0.set_line_marker(i, markers[i])
            self.qtgui_time_sink_x_0_0.set_line_alpha(i, alphas[i])

        self._qtgui_time_sink_x_0_0_win = sip.wrapinstance(self.qtgui_time_sink_x_0_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_time_sink_x_0_0_win, 18, 7, 1, 7)
        for r in range(18, 19):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(7, 14):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_time_sink_x_0 = qtgui.time_sink_c(
            1024, #size
            19e3, #samp_rate
            "Filtered RDS Signal", #name
            1, #number of inputs
            None # parent
        )
        self.qtgui_time_sink_x_0.set_update_time(0.10)
        self.qtgui_time_sink_x_0.set_y_axis(-1, 1)

        self.qtgui_time_sink_x_0.set_y_label('Amplitude', "")

        self.qtgui_time_sink_x_0.enable_tags(True)
        self.qtgui_time_sink_x_0.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, 0, "")
        self.qtgui_time_sink_x_0.enable_autoscale(True)
        self.qtgui_time_sink_x_0.enable_grid(True)
        self.qtgui_time_sink_x_0.enable_axis_labels(True)
        self.qtgui_time_sink_x_0.enable_control_panel(True)
        self.qtgui_time_sink_x_0.enable_stem_plot(False)


        labels = ['Signal 1', 'Signal 2', 'Signal 3', 'Signal 4', 'Signal 5',
            'Signal 6', 'Signal 7', 'Signal 8', 'Signal 9', 'Signal 10']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ['blue', 'red', 'green', 'black', 'cyan',
            'magenta', 'yellow', 'dark red', 'dark green', 'dark blue']
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]
        styles = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        markers = [-1, -1, -1, -1, -1,
            -1, -1, -1, -1, -1]


        for i in range(2):
            if len(labels[i]) == 0:
                if (i % 2 == 0):
                    self.qtgui_time_sink_x_0.set_line_label(i, "Re{{Data {0}}}".format(i/2))
                else:
                    self.qtgui_time_sink_x_0.set_line_label(i, "Im{{Data {0}}}".format(i/2))
            else:
                self.qtgui_time_sink_x_0.set_line_label(i, labels[i])
            self.qtgui_time_sink_x_0.set_line_width(i, widths[i])
            self.qtgui_time_sink_x_0.set_line_color(i, colors[i])
            self.qtgui_time_sink_x_0.set_line_style(i, styles[i])
            self.qtgui_time_sink_x_0.set_line_marker(i, markers[i])
            self.qtgui_time_sink_x_0.set_line_alpha(i, alphas[i])

        self._qtgui_time_sink_x_0_win = sip.wrapinstance(self.qtgui_time_sink_x_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_time_sink_x_0_win, 11, 9, 6, 5)
        for r in range(11, 17):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(9, 14):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_freq_sink_x_0_0_0_0 = qtgui.freq_sink_f(
            4096, #size
            window.WIN_KAISER, #wintype
            0, #fc
            working_samp_rate, #bw
            "Demodulated FM", #name
            1,
            None # parent
        )
        self.qtgui_freq_sink_x_0_0_0_0.set_update_time(0.10)
        self.qtgui_freq_sink_x_0_0_0_0.set_y_axis((-140), 10)
        self.qtgui_freq_sink_x_0_0_0_0.set_y_label('Relative Gain', 'dB')
        self.qtgui_freq_sink_x_0_0_0_0.set_trigger_mode(qtgui.TRIG_MODE_AUTO, 0.0, 0, "")
        self.qtgui_freq_sink_x_0_0_0_0.enable_autoscale(True)
        self.qtgui_freq_sink_x_0_0_0_0.enable_grid(True)
        self.qtgui_freq_sink_x_0_0_0_0.set_fft_average(1.0)
        self.qtgui_freq_sink_x_0_0_0_0.enable_axis_labels(True)
        self.qtgui_freq_sink_x_0_0_0_0.enable_control_panel(True)
        self.qtgui_freq_sink_x_0_0_0_0.set_fft_window_normalized(True)


        self.qtgui_freq_sink_x_0_0_0_0.set_plot_pos_half(not True)

        labels = ['', '', '', '', '',
            '', '', '', '', '']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ["blue", "red", "green", "black", "cyan",
            "magenta", "yellow", "dark red", "dark green", "dark blue"]
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]

        for i in range(1):
            if len(labels[i]) == 0:
                self.qtgui_freq_sink_x_0_0_0_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_freq_sink_x_0_0_0_0.set_line_label(i, labels[i])
            self.qtgui_freq_sink_x_0_0_0_0.set_line_width(i, widths[i])
            self.qtgui_freq_sink_x_0_0_0_0.set_line_color(i, colors[i])
            self.qtgui_freq_sink_x_0_0_0_0.set_line_alpha(i, alphas[i])

        self._qtgui_freq_sink_x_0_0_0_0_win = sip.wrapinstance(self.qtgui_freq_sink_x_0_0_0_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_freq_sink_x_0_0_0_0_win, 11, 1, 6, 4)
        for r in range(11, 17):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(1, 5):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_freq_sink_x_0_0 = qtgui.freq_sink_c(
            2048, #size
            window.WIN_KAISER, #wintype
            0, #fc
            19e3, #bw
            "RRC Filtered RDS Spectrum", #name
            1,
            None # parent
        )
        self.qtgui_freq_sink_x_0_0.set_update_time(0.10)
        self.qtgui_freq_sink_x_0_0.set_y_axis((-140), 10)
        self.qtgui_freq_sink_x_0_0.set_y_label('Relative Gain', 'dB')
        self.qtgui_freq_sink_x_0_0.set_trigger_mode(qtgui.TRIG_MODE_AUTO, 0.0, 0, "")
        self.qtgui_freq_sink_x_0_0.enable_autoscale(True)
        self.qtgui_freq_sink_x_0_0.enable_grid(True)
        self.qtgui_freq_sink_x_0_0.set_fft_average(1.0)
        self.qtgui_freq_sink_x_0_0.enable_axis_labels(True)
        self.qtgui_freq_sink_x_0_0.enable_control_panel(True)
        self.qtgui_freq_sink_x_0_0.set_fft_window_normalized(True)



        labels = ['', '', '', '', '',
            '', '', '', '', '']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ["blue", "red", "green", "black", "cyan",
            "magenta", "yellow", "dark red", "dark green", "dark blue"]
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]

        for i in range(1):
            if len(labels[i]) == 0:
                self.qtgui_freq_sink_x_0_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_freq_sink_x_0_0.set_line_label(i, labels[i])
            self.qtgui_freq_sink_x_0_0.set_line_width(i, widths[i])
            self.qtgui_freq_sink_x_0_0.set_line_color(i, colors[i])
            self.qtgui_freq_sink_x_0_0.set_line_alpha(i, alphas[i])

        self._qtgui_freq_sink_x_0_0_win = sip.wrapinstance(self.qtgui_freq_sink_x_0_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_freq_sink_x_0_0_win, 11, 5, 6, 4)
        for r in range(11, 17):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(5, 9):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_freq_sink_x_0 = qtgui.freq_sink_c(
            2048, #size
            window.WIN_KAISER, #wintype
            freq, #fc
            samp_rate, #bw
            "Raw RF Input", #name
            1,
            None # parent
        )
        self.qtgui_freq_sink_x_0.set_update_time(0.10)
        self.qtgui_freq_sink_x_0.set_y_axis((-140), 10)
        self.qtgui_freq_sink_x_0.set_y_label('Relative Gain', 'dB')
        self.qtgui_freq_sink_x_0.set_trigger_mode(qtgui.TRIG_MODE_AUTO, 0.0, 0, "")
        self.qtgui_freq_sink_x_0.enable_autoscale(True)
        self.qtgui_freq_sink_x_0.enable_grid(True)
        self.qtgui_freq_sink_x_0.set_fft_average(1.0)
        self.qtgui_freq_sink_x_0.enable_axis_labels(True)
        self.qtgui_freq_sink_x_0.enable_control_panel(True)
        self.qtgui_freq_sink_x_0.set_fft_window_normalized(True)



        labels = ['', '', '', '', '',
            '', '', '', '', '']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ["blue", "red", "green", "black", "cyan",
            "magenta", "yellow", "dark red", "dark green", "dark blue"]
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]

        for i in range(1):
            if len(labels[i]) == 0:
                self.qtgui_freq_sink_x_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_freq_sink_x_0.set_line_label(i, labels[i])
            self.qtgui_freq_sink_x_0.set_line_width(i, widths[i])
            self.qtgui_freq_sink_x_0.set_line_color(i, colors[i])
            self.qtgui_freq_sink_x_0.set_line_alpha(i, alphas[i])

        self._qtgui_freq_sink_x_0_win = sip.wrapinstance(self.qtgui_freq_sink_x_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_freq_sink_x_0_win, 5, 7, 6, 7)
        for r in range(5, 11):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(7, 14):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_const_sink_x_0_0_0 = qtgui.const_sink_c(
            1024, #size
            "Symbol Sync", #name
            1, #number of inputs
            None # parent
        )
        self.qtgui_const_sink_x_0_0_0.set_update_time(0.10)
        self.qtgui_const_sink_x_0_0_0.set_y_axis((-2), 2)
        self.qtgui_const_sink_x_0_0_0.set_x_axis((-2), 2)
        self.qtgui_const_sink_x_0_0_0.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, "")
        self.qtgui_const_sink_x_0_0_0.enable_autoscale(True)
        self.qtgui_const_sink_x_0_0_0.enable_grid(True)
        self.qtgui_const_sink_x_0_0_0.enable_axis_labels(True)


        labels = ['', '', '', '', '',
            '', '', '', '', '']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ["blue", "red", "green", "black", "cyan",
            "magenta", "yellow", "dark red", "dark green", "dark blue"]
        styles = [0, 0, 0, 0, 0,
            0, 0, 0, 0, 0]
        markers = [0, 0, 0, 0, 0,
            0, 0, 0, 0, 0]
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]

        for i in range(1):
            if len(labels[i]) == 0:
                self.qtgui_const_sink_x_0_0_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_const_sink_x_0_0_0.set_line_label(i, labels[i])
            self.qtgui_const_sink_x_0_0_0.set_line_width(i, widths[i])
            self.qtgui_const_sink_x_0_0_0.set_line_color(i, colors[i])
            self.qtgui_const_sink_x_0_0_0.set_line_style(i, styles[i])
            self.qtgui_const_sink_x_0_0_0.set_line_marker(i, markers[i])
            self.qtgui_const_sink_x_0_0_0.set_line_alpha(i, alphas[i])

        self._qtgui_const_sink_x_0_0_0_win = sip.wrapinstance(self.qtgui_const_sink_x_0_0_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_const_sink_x_0_0_0_win, 23, 0, 6, 4)
        for r in range(23, 29):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(0, 4):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_const_sink_x_0_0 = qtgui.const_sink_c(
            1024, #size
            "Costas Loop", #name
            1, #number of inputs
            None # parent
        )
        self.qtgui_const_sink_x_0_0.set_update_time(0.10)
        self.qtgui_const_sink_x_0_0.set_y_axis((-2), 2)
        self.qtgui_const_sink_x_0_0.set_x_axis((-2), 2)
        self.qtgui_const_sink_x_0_0.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, "")
        self.qtgui_const_sink_x_0_0.enable_autoscale(False)
        self.qtgui_const_sink_x_0_0.enable_grid(True)
        self.qtgui_const_sink_x_0_0.enable_axis_labels(True)


        labels = ['', '', '', '', '',
            '', '', '', '', '']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ["blue", "red", "green", "black", "cyan",
            "magenta", "yellow", "dark red", "dark green", "dark blue"]
        styles = [0, 0, 0, 0, 0,
            0, 0, 0, 0, 0]
        markers = [0, 0, 0, 0, 0,
            0, 0, 0, 0, 0]
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]

        for i in range(1):
            if len(labels[i]) == 0:
                self.qtgui_const_sink_x_0_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_const_sink_x_0_0.set_line_label(i, labels[i])
            self.qtgui_const_sink_x_0_0.set_line_width(i, widths[i])
            self.qtgui_const_sink_x_0_0.set_line_color(i, colors[i])
            self.qtgui_const_sink_x_0_0.set_line_style(i, styles[i])
            self.qtgui_const_sink_x_0_0.set_line_marker(i, markers[i])
            self.qtgui_const_sink_x_0_0.set_line_alpha(i, alphas[i])

        self._qtgui_const_sink_x_0_0_win = sip.wrapinstance(self.qtgui_const_sink_x_0_0.qwidget(), Qt.QWidget)
        self.top_grid_layout.addWidget(self._qtgui_const_sink_x_0_0_win, 23, 4, 6, 4)
        for r in range(23, 29):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(4, 8):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.low_pass_filter_1 = filter.fir_filter_ccf(
            10,
            firdes.low_pass(
                1,
                working_samp_rate,
                6e3,
                1e3,
                window.WIN_HAMMING,
                6.76))
        self.low_pass_filter_0 = filter.fir_filter_ccf(
            (int(samp_rate/working_samp_rate)),
            firdes.low_pass(
                1,
                samp_rate,
                (chan_width//2),
                transition_width,
                window.WIN_KAISER,
                6.76))
        self._freq_selected_range = qtgui.Range(10e6, 500e6, 10e3, 95.9e6, 200)
        self._freq_selected_win = qtgui.RangeWidget(self._freq_selected_range, self.set_freq_selected, "Freqeuncy", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_grid_layout.addWidget(self._freq_selected_win, 0, 1, 1, 5)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(1, 6):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.fir_filter_xxx_2 = filter.fir_filter_ccf(1, rrc_taps_manchester)
        self.fir_filter_xxx_2.declare_sample_delay(0)
        self.fir_filter_xxx_0_0 = filter.fir_filter_fcc(1, band_pass_filter_19kHz_taps)
        self.fir_filter_xxx_0_0.declare_sample_delay(0)
        self.fir_filter_xxx_0 = filter.fir_filter_fcc(1, rds_band_pass_filter_taps)
        self.fir_filter_xxx_0.declare_sample_delay(0)
        self.epy_block_1 = epy_block_1.blk(output_file='rds_info.txt')
        self.epy_block_0 = epy_block_0.blk(output_file="rdd_test_text")
        self.eclypse_z7_udp_source_sc16_0 = eclypse_z7_udp_sc16.udp_source_sc16(
            board_ip="192.168.1.10",
            ctrl_port=5002,
            data_port=5001,
            channel_mode='ch2',
            freq=freq,
            cic_decim=cic_decimation,
            shift_ch1=ch1_post_fir_shift,
            shift_ch2=ch2_post_fir_shift,
            scale_mode='q15',
            digital_gain=digital_gain,
            auto_conjugate=True,
            payload_big_endian=False,
            enable_ctrl=True,
            clip_poll_sec=1.0,
        )
        self.digital_symbol_sync_xx_0_0 = digital.symbol_sync_cc(
            digital.TED_GARDNER,
            16,
            sync_loop_bw,
            0.9,
            1,
            0.02,
            1,
            digital.constellation_bpsk().base(),
            digital.IR_MMSE_8TAP,
            128,
            [])
        self.digital_diff_decoder_bb_0_0 = digital.diff_decoder_bb(2, digital.DIFF_DIFFERENTIAL)
        self.digital_costas_loop_cc_0 = digital.costas_loop_cc(loop_bw, 2, False)
        self.digital_constellation_decoder_cb_0 = digital.constellation_decoder_cb(bpsk)
        self.blocks_multiply_xx_1 = blocks.multiply_vcc(1)
        self.blocks_multiply_xx_0 = blocks.multiply_vcc(1)
        self.blocks_multiply_const_vxx_0 = blocks.multiply_const_ff((volume/10))
        self.blocks_char_to_float_0_0 = blocks.char_to_float(1, 1)
        self.audio_sink_0 = audio.sink(32000, '', True)
        self.analog_wfm_rcv_0 = analog.wfm_rcv(
        	quad_rate=working_samp_rate,
        	audio_decimation=1,
        )
        self.analog_agc_xx_0 = analog.agc_cc((1e-2), 1.0, 20, 65536)
        self.analog_agc2_xx_0 = analog.agc2_cc((1e-2), (1e-3), 0.650, 400, 1e3)
        self._Possible_Frequencies_tool_bar = Qt.QToolBar(self)

        if lambda d: "<div style='font-size: 18pt;'>" + "<br>".join([f"<b>{k}:</b> <b>{v}:</b>" for k, v in d.items()]) + "</div>":
            self._Possible_Frequencies_formatter = lambda d: "<div style='font-size: 18pt;'>" + "<br>".join([f"<b>{k}:</b> <b>{v}:</b>" for k, v in d.items()]) + "</div>"
        else:
            self._Possible_Frequencies_formatter = lambda x: repr(x)

        self._Possible_Frequencies_tool_bar.addWidget(Qt.QLabel("<div style='font-size: 18pt;'> <b>Possible Freqs (MHz):       </b>"))
        self._Possible_Frequencies_label = Qt.QLabel(str(self._Possible_Frequencies_formatter(self.Possible_Frequencies)))
        self._Possible_Frequencies_tool_bar.addWidget(self._Possible_Frequencies_label)
        self.top_grid_layout.addWidget(self._Possible_Frequencies_tool_bar, 1, 8, 4, 4)
        for r in range(1, 5):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(8, 12):
            self.top_grid_layout.setColumnStretch(c, 1)
        self._Nyquist_Zone_tool_bar = Qt.QToolBar(self)

        if None:
            self._Nyquist_Zone_formatter = None
        else:
            self._Nyquist_Zone_formatter = lambda x: eng_notation.num_to_str(x)

        self._Nyquist_Zone_tool_bar.addWidget(Qt.QLabel("<b>Nyquist Zone: </b>"))
        self._Nyquist_Zone_label = Qt.QLabel(str(self._Nyquist_Zone_formatter(self.Nyquist_Zone)))
        self._Nyquist_Zone_tool_bar.addWidget(self._Nyquist_Zone_label)
        self.top_grid_layout.addWidget(self._Nyquist_Zone_tool_bar, 0, 11, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(11, 12):
            self.top_grid_layout.setColumnStretch(c, 1)
        self._Current_Sample_Rate_tool_bar = Qt.QToolBar(self)

        if None:
            self._Current_Sample_Rate_formatter = None
        else:
            self._Current_Sample_Rate_formatter = lambda x: eng_notation.num_to_str(x)

        self._Current_Sample_Rate_tool_bar.addWidget(Qt.QLabel("<b>Current Sample Rate: </b>"))
        self._Current_Sample_Rate_label = Qt.QLabel(str(self._Current_Sample_Rate_formatter(self.Current_Sample_Rate)))
        self._Current_Sample_Rate_tool_bar.addWidget(self._Current_Sample_Rate_label)
        self.top_grid_layout.addWidget(self._Current_Sample_Rate_tool_bar, 0, 10, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(10, 11):
            self.top_grid_layout.setColumnStretch(c, 1)
        self._Base_freq_tool_bar = Qt.QToolBar(self)

        if None:
            self._Base_freq_formatter = None
        else:
            self._Base_freq_formatter = lambda x: eng_notation.num_to_str(x)

        self._Base_freq_tool_bar.addWidget(Qt.QLabel("<b>First Nyquist Zone Freq: </b>"))
        self._Base_freq_label = Qt.QLabel(str(self._Base_freq_formatter(self.Base_freq)))
        self._Base_freq_tool_bar.addWidget(self._Base_freq_label)
        self.top_grid_layout.addWidget(self._Base_freq_tool_bar, 0, 12, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(12, 13):
            self.top_grid_layout.setColumnStretch(c, 1)


        ##################################################
        # Connections
        ##################################################
        self.connect((self.analog_agc2_xx_0, 0), (self.digital_symbol_sync_xx_0_0, 0))
        self.connect((self.analog_agc2_xx_0, 0), (self.qtgui_freq_sink_x_0_0, 0))
        self.connect((self.analog_agc2_xx_0, 0), (self.qtgui_time_sink_x_0, 0))
        self.connect((self.analog_agc_xx_0, 0), (self.blocks_multiply_xx_0, 0))
        self.connect((self.analog_agc_xx_0, 0), (self.blocks_multiply_xx_0, 1))
        self.connect((self.analog_agc_xx_0, 0), (self.blocks_multiply_xx_0, 2))
        self.connect((self.analog_wfm_rcv_0, 0), (self.fir_filter_xxx_0, 0))
        self.connect((self.analog_wfm_rcv_0, 0), (self.fir_filter_xxx_0_0, 0))
        self.connect((self.analog_wfm_rcv_0, 0), (self.qtgui_freq_sink_x_0_0_0_0, 0))
        self.connect((self.analog_wfm_rcv_0, 0), (self.rational_resampler_xxx_0, 0))
        self.connect((self.blocks_char_to_float_0_0, 0), (self.epy_block_0, 0))
        self.connect((self.blocks_char_to_float_0_0, 0), (self.qtgui_time_sink_x_0_1, 0))
        self.connect((self.blocks_multiply_const_vxx_0, 0), (self.audio_sink_0, 0))
        self.connect((self.blocks_multiply_xx_0, 0), (self.blocks_multiply_xx_1, 1))
        self.connect((self.blocks_multiply_xx_1, 0), (self.low_pass_filter_1, 0))
        self.connect((self.digital_constellation_decoder_cb_0, 0), (self.digital_diff_decoder_bb_0_0, 0))
        self.connect((self.digital_costas_loop_cc_0, 0), (self.digital_constellation_decoder_cb_0, 0))
        self.connect((self.digital_costas_loop_cc_0, 0), (self.qtgui_const_sink_x_0_0, 0))
        self.connect((self.digital_costas_loop_cc_0, 2), (self.qtgui_time_sink_x_0_0, 1))
        self.connect((self.digital_costas_loop_cc_0, 1), (self.qtgui_time_sink_x_0_0, 0))
        self.connect((self.digital_costas_loop_cc_0, 3), (self.qtgui_time_sink_x_0_0, 2))
        self.connect((self.digital_diff_decoder_bb_0_0, 0), (self.blocks_char_to_float_0_0, 0))
        self.connect((self.digital_diff_decoder_bb_0_0, 0), (self.epy_block_1, 0))
        self.connect((self.digital_symbol_sync_xx_0_0, 0), (self.digital_costas_loop_cc_0, 0))
        self.connect((self.digital_symbol_sync_xx_0_0, 0), (self.qtgui_const_sink_x_0_0_0, 0))
        self.connect((self.digital_symbol_sync_xx_0_0, 3), (self.qtgui_time_sink_x_2, 2))
        self.connect((self.digital_symbol_sync_xx_0_0, 1), (self.qtgui_time_sink_x_2, 0))
        self.connect((self.digital_symbol_sync_xx_0_0, 2), (self.qtgui_time_sink_x_2, 1))
        self.connect((self.eclypse_z7_udp_source_sc16_0, 0), (self.low_pass_filter_0, 0))
        self.connect((self.eclypse_z7_udp_source_sc16_0, 0), (self.qtgui_freq_sink_x_0, 0))
        self.connect((self.eclypse_z7_udp_source_sc16_0, 0), (self.qtgui_time_sink_x_1, 0))
        self.connect((self.fir_filter_xxx_0, 0), (self.blocks_multiply_xx_1, 0))
        self.connect((self.fir_filter_xxx_0_0, 0), (self.analog_agc_xx_0, 0))
        self.connect((self.fir_filter_xxx_2, 0), (self.analog_agc2_xx_0, 0))
        self.connect((self.low_pass_filter_0, 0), (self.analog_wfm_rcv_0, 0))
        self.connect((self.low_pass_filter_1, 0), (self.rational_resampler_xxx_1, 0))
        self.connect((self.rational_resampler_xxx_0, 0), (self.blocks_multiply_const_vxx_0, 0))
        self.connect((self.rational_resampler_xxx_1, 0), (self.fir_filter_xxx_2, 0))


    def closeEvent(self, event):
        self.settings = Qt.QSettings("GNU Radio", "eclpysz7_fm_radio_sc16")
        self.settings.setValue("geometry", self.saveGeometry())
        self.stop()
        self.wait()

        event.accept()

    def get_base_samp_rate(self):
        return self.base_samp_rate

    def set_base_samp_rate(self, base_samp_rate):
        self.base_samp_rate = base_samp_rate
        self.set_nyquist(self.base_samp_rate / 2)
        self.set_samp_rate((self.base_samp_rate/self.cic_decimation)*self.fir_decimation_factor)

    def get_nyquist(self):
        return self.nyquist

    def set_nyquist(self, nyquist):
        self.nyquist = nyquist
        self.set_Possible_Frequencies({"Zone 1" : helpers.get_freqeuncy(1, self.freq, self.nyquist)/(1e6), "Zone 2" : helpers.get_freqeuncy(2, self.freq, self.nyquist)/(1e6), "Zone 3" : helpers.get_freqeuncy(3, self.freq, self.nyquist)/(1e6), "Zone 4" : helpers.get_freqeuncy(4, self.freq, self.nyquist)/(1e6), "Zone 5" : helpers.get_freqeuncy(5, self.freq, self.nyquist)/(1e6), "Zone 6" : helpers.get_freqeuncy(6, self.freq, self.nyquist)/(1e6), "Zone 7" : helpers.get_freqeuncy(7, self.freq, self.nyquist)/(1e6), "Zone 8" : helpers.get_freqeuncy(8, self.freq, self.nyquist)/(1e6)})
        self.set_freq(helpers.get_base_freqeuncy(self.nyquist_zone, self.freq_selected, self.nyquist))
        self.set_nyquist_zone(int(self.freq_selected // self.nyquist) + 1)

    def get_freq_selected(self):
        return self.freq_selected

    def set_freq_selected(self, freq_selected):
        self.freq_selected = freq_selected
        self.set_freq(helpers.get_base_freqeuncy(self.nyquist_zone, self.freq_selected, self.nyquist))
        self.set_nyquist_zone(int(self.freq_selected // self.nyquist) + 1)

    def get_nyquist_zone(self):
        return self.nyquist_zone

    def set_nyquist_zone(self, nyquist_zone):
        self.nyquist_zone = nyquist_zone
        self.set_Nyquist_Zone(self.nyquist_zone)
        self.set_freq(helpers.get_base_freqeuncy(self.nyquist_zone, self.freq_selected, self.nyquist))

    def get_fir_decimation_factor(self):
        return self.fir_decimation_factor

    def set_fir_decimation_factor(self, fir_decimation_factor):
        self.fir_decimation_factor = fir_decimation_factor
        self.set_samp_rate((self.base_samp_rate/self.cic_decimation)*self.fir_decimation_factor)

    def get_cic_decimation(self):
        return self.cic_decimation

    def set_cic_decimation(self, cic_decimation):
        self.cic_decimation = cic_decimation
        self._cic_decimation_callback(self.cic_decimation)
        self.set_samp_rate((self.base_samp_rate/self.cic_decimation)*self.fir_decimation_factor)
        self.eclypse_z7_udp_source_sc16_0.set_cic_decim(self.cic_decimation)

    def get_working_samp_rate(self):
        return self.working_samp_rate

    def set_working_samp_rate(self, working_samp_rate):
        self.working_samp_rate = working_samp_rate
        self.set_band_pass_filter_19kHz_taps(firdes.complex_band_pass(3, self.working_samp_rate, -19.8e3, -18.2e3, 200, window.WIN_BLACKMAN, 6.76))
        self.set_rds_band_pass_filter_taps(firdes.complex_band_pass(3.0, self.working_samp_rate, 54e3, 60e3, 1e3, window.WIN_BLACKMAN, 6.76))
        self.low_pass_filter_1.set_taps(firdes.low_pass(1, self.working_samp_rate, 6e3, 1e3, window.WIN_HAMMING, 6.76))
        self.qtgui_freq_sink_x_0_0_0_0.set_frequency_range(0, self.working_samp_rate)

    def get_samp_rate(self):
        return self.samp_rate

    def set_samp_rate(self, samp_rate):
        self.samp_rate = samp_rate
        self.set_Current_Sample_Rate(self.samp_rate)
        self.low_pass_filter_0.set_taps(firdes.low_pass(1, self.samp_rate, (self.chan_width//2), self.transition_width, window.WIN_KAISER, 6.76))
        self.qtgui_freq_sink_x_0.set_frequency_range(self.freq, self.samp_rate)
        self.qtgui_time_sink_x_1.set_samp_rate(self.samp_rate)

    def get_rrc_taps(self):
        return self.rrc_taps

    def set_rrc_taps(self, rrc_taps):
        self.rrc_taps = rrc_taps
        self.set_rrc_taps_manchester([self.rrc_taps[n] - self.rrc_taps[n+8] for n in range(len(self.rrc_taps)-8)])

    def get_freq(self):
        return self.freq

    def set_freq(self, freq):
        self.freq = freq
        self.set_Base_freq(self.freq)
        self.set_Possible_Frequencies({"Zone 1" : helpers.get_freqeuncy(1, self.freq, self.nyquist)/(1e6), "Zone 2" : helpers.get_freqeuncy(2, self.freq, self.nyquist)/(1e6), "Zone 3" : helpers.get_freqeuncy(3, self.freq, self.nyquist)/(1e6), "Zone 4" : helpers.get_freqeuncy(4, self.freq, self.nyquist)/(1e6), "Zone 5" : helpers.get_freqeuncy(5, self.freq, self.nyquist)/(1e6), "Zone 6" : helpers.get_freqeuncy(6, self.freq, self.nyquist)/(1e6), "Zone 7" : helpers.get_freqeuncy(7, self.freq, self.nyquist)/(1e6), "Zone 8" : helpers.get_freqeuncy(8, self.freq, self.nyquist)/(1e6)})
        self.eclypse_z7_udp_source_sc16_0.set_freq(self.freq)
        self.qtgui_freq_sink_x_0.set_frequency_range(self.freq, self.samp_rate)

    def get_chan_width(self):
        return self.chan_width

    def set_chan_width(self, chan_width):
        self.chan_width = chan_width
        self.set_transition_width(self.chan_width/10)
        self.low_pass_filter_0.set_taps(firdes.low_pass(1, self.samp_rate, (self.chan_width//2), self.transition_width, window.WIN_KAISER, 6.76))

    def get_volume(self):
        return self.volume

    def set_volume(self, volume):
        self.volume = volume
        self.blocks_multiply_const_vxx_0.set_k((self.volume/10))

    def get_transition_width(self):
        return self.transition_width

    def set_transition_width(self, transition_width):
        self.transition_width = transition_width
        self.low_pass_filter_0.set_taps(firdes.low_pass(1, self.samp_rate, (self.chan_width//2), self.transition_width, window.WIN_KAISER, 6.76))

    def get_sync_loop_bw(self):
        return self.sync_loop_bw

    def set_sync_loop_bw(self, sync_loop_bw):
        self.sync_loop_bw = sync_loop_bw
        self.digital_symbol_sync_xx_0_0.set_loop_bandwidth(self.sync_loop_bw)

    def get_rrc_taps_manchester(self):
        return self.rrc_taps_manchester

    def set_rrc_taps_manchester(self, rrc_taps_manchester):
        self.rrc_taps_manchester = rrc_taps_manchester
        self.fir_filter_xxx_2.set_taps(self.rrc_taps_manchester)

    def get_rds_band_pass_filter_taps(self):
        return self.rds_band_pass_filter_taps

    def set_rds_band_pass_filter_taps(self, rds_band_pass_filter_taps):
        self.rds_band_pass_filter_taps = rds_band_pass_filter_taps
        self.fir_filter_xxx_0.set_taps(self.rds_band_pass_filter_taps)

    def get_loop_bw(self):
        return self.loop_bw

    def set_loop_bw(self, loop_bw):
        self.loop_bw = loop_bw
        self.digital_costas_loop_cc_0.set_loop_bandwidth(self.loop_bw)

    def get_digital_gain(self):
        return self.digital_gain

    def set_digital_gain(self, digital_gain):
        self.digital_gain = digital_gain
        self.eclypse_z7_udp_source_sc16_0.set_digital_gain(self.digital_gain)

    def get_ch2_post_fir_shift(self):
        return self.ch2_post_fir_shift

    def set_ch2_post_fir_shift(self, ch2_post_fir_shift):
        self.ch2_post_fir_shift = ch2_post_fir_shift
        self._ch2_post_fir_shift_callback(self.ch2_post_fir_shift)
        self.eclypse_z7_udp_source_sc16_0.set_shift_ch2(self.ch2_post_fir_shift)

    def get_ch1_post_fir_shift(self):
        return self.ch1_post_fir_shift

    def set_ch1_post_fir_shift(self, ch1_post_fir_shift):
        self.ch1_post_fir_shift = ch1_post_fir_shift
        self._ch1_post_fir_shift_callback(self.ch1_post_fir_shift)
        self.eclypse_z7_udp_source_sc16_0.set_shift_ch1(self.ch1_post_fir_shift)

    def get_bpsk(self):
        return self.bpsk

    def set_bpsk(self, bpsk):
        self.bpsk = bpsk
        self.digital_constellation_decoder_cb_0.set_constellation(self.bpsk)

    def get_band_pass_filter_19kHz_taps(self):
        return self.band_pass_filter_19kHz_taps

    def set_band_pass_filter_19kHz_taps(self, band_pass_filter_19kHz_taps):
        self.band_pass_filter_19kHz_taps = band_pass_filter_19kHz_taps
        self.fir_filter_xxx_0_0.set_taps(self.band_pass_filter_19kHz_taps)

    def get_Possible_Frequencies(self):
        return self.Possible_Frequencies

    def set_Possible_Frequencies(self, Possible_Frequencies):
        self.Possible_Frequencies = Possible_Frequencies
        Qt.QMetaObject.invokeMethod(self._Possible_Frequencies_label, "setText", Qt.Q_ARG("QString", str(self._Possible_Frequencies_formatter(self.Possible_Frequencies))))

    def get_Nyquist_Zone(self):
        return self.Nyquist_Zone

    def set_Nyquist_Zone(self, Nyquist_Zone):
        self.Nyquist_Zone = Nyquist_Zone
        Qt.QMetaObject.invokeMethod(self._Nyquist_Zone_label, "setText", Qt.Q_ARG("QString", str(self._Nyquist_Zone_formatter(self.Nyquist_Zone))))

    def get_Current_Sample_Rate(self):
        return self.Current_Sample_Rate

    def set_Current_Sample_Rate(self, Current_Sample_Rate):
        self.Current_Sample_Rate = Current_Sample_Rate
        Qt.QMetaObject.invokeMethod(self._Current_Sample_Rate_label, "setText", Qt.Q_ARG("QString", str(self._Current_Sample_Rate_formatter(self.Current_Sample_Rate))))

    def get_Base_freq(self):
        return self.Base_freq

    def set_Base_freq(self, Base_freq):
        self.Base_freq = Base_freq
        Qt.QMetaObject.invokeMethod(self._Base_freq_label, "setText", Qt.Q_ARG("QString", str(self._Base_freq_formatter(self.Base_freq))))




def main(top_block_cls=eclpysz7_fm_radio_sc16, options=None):

    qapp = Qt.QApplication(sys.argv)

    tb = top_block_cls()

    tb.start()

    tb.show()

    def sig_handler(sig=None, frame=None):
        tb.stop()
        tb.wait()

        Qt.QApplication.quit()

    signal.signal(signal.SIGINT, sig_handler)
    signal.signal(signal.SIGTERM, sig_handler)

    timer = Qt.QTimer()
    timer.start(500)
    timer.timeout.connect(lambda: None)

    qapp.exec_()

if __name__ == '__main__':
    main()
