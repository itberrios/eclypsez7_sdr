#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#
# SPDX-License-Identifier: GPL-3.0
#
# GNU Radio Python Flow Graph
# Title: Not titled yet
# Author: iberrios
# GNU Radio version: 3.10.9.2

from PyQt5 import Qt
from gnuradio import qtgui
from PyQt5 import QtCore
from PyQt5.QtCore import QObject, pyqtSlot
from gnuradio import analog
from gnuradio import audio
from gnuradio import blocks
import pmt
from gnuradio import filter
from gnuradio.filter import firdes
from gnuradio import gr
from gnuradio.fft import window
import sys
import signal
from PyQt5 import Qt
from argparse import ArgumentParser
from gnuradio.eng_arg import eng_float, intx
from gnuradio import eng_notation
import default_epy_block_0 as epy_block_0  # embedded python block
import default_epy_block_0_0_0 as epy_block_0_0_0  # embedded python block
import sip



class default(gr.top_block, Qt.QWidget):

    def __init__(self):
        gr.top_block.__init__(self, "Not titled yet", catch_exceptions=True)
        Qt.QWidget.__init__(self)
        self.setWindowTitle("Not titled yet")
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

        self.settings = Qt.QSettings("GNU Radio", "default")

        try:
            geometry = self.settings.value("geometry")
            if geometry:
                self.restoreGeometry(geometry)
        except BaseException as exc:
            print(f"Qt GUI: Could not restore geometry: {str(exc)}", file=sys.stderr)

        ##################################################
        # Variables
        ##################################################
        self.zone = zone = 1
        self.mixer_mhz = mixer_mhz = 24.98
        self.inv = inv = (zone % 2) == 0
        self.fs_adc_mhz = fs_adc_mhz = 122.88
        self.rf_center = rf_center = (zone * fs_adc_mhz / 2.0 - mixer_mhz) if inv else ((zone - 1) * fs_adc_mhz / 2.0 + mixer_mhz)
        self.x_start_hi = x_start_hi = rf_center - (11.9 if inv else 12.1)
        self.bin_slot = bin_slot = 15
        self.tuned_rf_hz = tuned_rf_hz = (x_start_hi + 0.1 + bin_slot * 0.2) * 1e6
        self.start_bin = start_bin = 68
        self.samp_rate = samp_rate = 25.6e6 / 128
        self.n_bins = n_bins = 120
        self.invert_spectrum = invert_spectrum = False
        self.gain = gain = 1
        self.alpha = alpha = 0.001

        ##################################################
        # Blocks
        ##################################################

        _invert_spectrum_check_box = Qt.QCheckBox("Invert Spectrum")
        self._invert_spectrum_choices = {True: True, False: False}
        self._invert_spectrum_choices_inv = dict((v,k) for k,v in self._invert_spectrum_choices.items())
        self._invert_spectrum_callback = lambda i: Qt.QMetaObject.invokeMethod(_invert_spectrum_check_box, "setChecked", Qt.Q_ARG("bool", self._invert_spectrum_choices_inv[i]))
        self._invert_spectrum_callback(self.invert_spectrum)
        _invert_spectrum_check_box.stateChanged.connect(lambda i: self.set_invert_spectrum(self._invert_spectrum_choices[bool(i)]))
        self.top_layout.addWidget(_invert_spectrum_check_box)
        self._gain_range = qtgui.Range(0, 10, 1, 1, 200)
        self._gain_win = qtgui.RangeWidget(self._gain_range, self.set_gain, "Gain", "counter_slider", int, QtCore.Qt.Horizontal)
        self.top_layout.addWidget(self._gain_win)
        self._bin_slot_range = qtgui.Range(0, (n_bins-1), 1, 15, 200)
        self._bin_slot_win = qtgui.RangeWidget(self._bin_slot_range, self.set_bin_slot, "Bin Splot", "counter_slider", int, QtCore.Qt.Horizontal)
        self.top_layout.addWidget(self._bin_slot_win)
        self._alpha_range = qtgui.Range(0, 1, 0.001, 0.001, 200)
        self._alpha_win = qtgui.RangeWidget(self._alpha_range, self.set_alpha, "FFT Stitch alpha", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_layout.addWidget(self._alpha_win)
        # Create the options list
        self._zone_options = [1, 2, 3, 4, 5]
        # Create the labels list
        self._zone_labels = ['1', '2', '3', '4', '5']
        # Create the combo box
        self._zone_tool_bar = Qt.QToolBar(self)
        self._zone_tool_bar.addWidget(Qt.QLabel("Ch Nyquist Zone" + ": "))
        self._zone_combo_box = Qt.QComboBox()
        self._zone_tool_bar.addWidget(self._zone_combo_box)
        for _label in self._zone_labels: self._zone_combo_box.addItem(_label)
        self._zone_callback = lambda i: Qt.QMetaObject.invokeMethod(self._zone_combo_box, "setCurrentIndex", Qt.Q_ARG("int", self._zone_options.index(i)))
        self._zone_callback(self.zone)
        self._zone_combo_box.currentIndexChanged.connect(
            lambda i: self.set_zone(self._zone_options[i]))
        # Create the radio buttons
        self.top_layout.addWidget(self._zone_tool_bar)
        self.rational_resampler_xxx_0 = filter.rational_resampler_fff(
                interpolation=24,
                decimation=25,
                taps=[],
                fractional_bw=0)
        self.qtgui_vector_sink_f_0_0 = qtgui.vector_sink_f(
            7680,
            x_start_hi,
            ((samp_rate*10**-3)/n_bins),
            "x-Axis",
            "y-Axis",
            "24 MHz Spectrum BW - 3.125 kHz RBW",
            1, # Number of inputs
            None # parent
        )
        self.qtgui_vector_sink_f_0_0.set_update_time(0.10)
        self.qtgui_vector_sink_f_0_0.set_y_axis((-140), 10)
        self.qtgui_vector_sink_f_0_0.enable_autoscale(True)
        self.qtgui_vector_sink_f_0_0.enable_grid(True)
        self.qtgui_vector_sink_f_0_0.set_x_axis_units("")
        self.qtgui_vector_sink_f_0_0.set_y_axis_units("")
        self.qtgui_vector_sink_f_0_0.set_ref_level(0)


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
                self.qtgui_vector_sink_f_0_0.set_line_label(i, "Data {0}".format(i))
            else:
                self.qtgui_vector_sink_f_0_0.set_line_label(i, labels[i])
            self.qtgui_vector_sink_f_0_0.set_line_width(i, widths[i])
            self.qtgui_vector_sink_f_0_0.set_line_color(i, colors[i])
            self.qtgui_vector_sink_f_0_0.set_line_alpha(i, alphas[i])

        self._qtgui_vector_sink_f_0_0_win = sip.wrapinstance(self.qtgui_vector_sink_f_0_0.qwidget(), Qt.QWidget)
        self.top_layout.addWidget(self._qtgui_vector_sink_f_0_0_win)
        self.epy_block_0_0_0 = epy_block_0_0_0.blk(invert_spectrum=invert_spectrum, alpha=alpha)
        self.epy_block_0 = epy_block_0.blk(bin_slot=bin_slot, invert_spectrum=invert_spectrum)
        self.blocks_multiply_const_vxx_0 = blocks.multiply_const_ff(gain)
        self.blocks_file_source_0 = blocks.file_source(gr.sizeof_gr_complex*n_bins, '/home/iberrios/Documents/learning/fpga/eclypsez7_sdr/eclypsez7_sdr/scripts/data_capture/captures/spectrum_opt3b_20261212_194057_ch1_v120_rf_200k_cf32.bin', True, 0, 0)
        self.blocks_file_source_0.set_begin_tag(pmt.PMT_NIL)
        self.audio_sink_0 = audio.sink(48000, '', True)
        self.analog_wfm_rcv_0 = analog.wfm_rcv(
        	quad_rate=samp_rate,
        	audio_decimation=4,
        )


        ##################################################
        # Connections
        ##################################################
        self.connect((self.analog_wfm_rcv_0, 0), (self.rational_resampler_xxx_0, 0))
        self.connect((self.blocks_file_source_0, 0), (self.epy_block_0, 0))
        self.connect((self.blocks_file_source_0, 0), (self.epy_block_0_0_0, 0))
        self.connect((self.blocks_multiply_const_vxx_0, 0), (self.audio_sink_0, 0))
        self.connect((self.epy_block_0, 0), (self.analog_wfm_rcv_0, 0))
        self.connect((self.epy_block_0_0_0, 0), (self.qtgui_vector_sink_f_0_0, 0))
        self.connect((self.rational_resampler_xxx_0, 0), (self.blocks_multiply_const_vxx_0, 0))


    def closeEvent(self, event):
        self.settings = Qt.QSettings("GNU Radio", "default")
        self.settings.setValue("geometry", self.saveGeometry())
        self.stop()
        self.wait()

        event.accept()

    def get_zone(self):
        return self.zone

    def set_zone(self, zone):
        self.zone = zone
        self.set_inv((self.zone % 2) == 0)
        self.set_rf_center((self.zone * self.fs_adc_mhz / 2.0 - self.mixer_mhz) if self.inv else ((self.zone - 1) * self.fs_adc_mhz / 2.0 + self.mixer_mhz))
        self._zone_callback(self.zone)

    def get_mixer_mhz(self):
        return self.mixer_mhz

    def set_mixer_mhz(self, mixer_mhz):
        self.mixer_mhz = mixer_mhz
        self.set_rf_center((self.zone * self.fs_adc_mhz / 2.0 - self.mixer_mhz) if self.inv else ((self.zone - 1) * self.fs_adc_mhz / 2.0 + self.mixer_mhz))

    def get_inv(self):
        return self.inv

    def set_inv(self, inv):
        self.inv = inv
        self.set_rf_center((self.zone * self.fs_adc_mhz / 2.0 - self.mixer_mhz) if self.inv else ((self.zone - 1) * self.fs_adc_mhz / 2.0 + self.mixer_mhz))
        self.set_x_start_hi(self.rf_center - (11.9 if self.inv else 12.1))

    def get_fs_adc_mhz(self):
        return self.fs_adc_mhz

    def set_fs_adc_mhz(self, fs_adc_mhz):
        self.fs_adc_mhz = fs_adc_mhz
        self.set_rf_center((self.zone * self.fs_adc_mhz / 2.0 - self.mixer_mhz) if self.inv else ((self.zone - 1) * self.fs_adc_mhz / 2.0 + self.mixer_mhz))

    def get_rf_center(self):
        return self.rf_center

    def set_rf_center(self, rf_center):
        self.rf_center = rf_center
        self.set_x_start_hi(self.rf_center - (11.9 if self.inv else 12.1))

    def get_x_start_hi(self):
        return self.x_start_hi

    def set_x_start_hi(self, x_start_hi):
        self.x_start_hi = x_start_hi
        self.set_tuned_rf_hz((self.x_start_hi + 0.1 + self.bin_slot * 0.2) * 1e6)
        self.qtgui_vector_sink_f_0_0.set_x_axis(self.x_start_hi, ((self.samp_rate*10**-3)/self.n_bins))

    def get_bin_slot(self):
        return self.bin_slot

    def set_bin_slot(self, bin_slot):
        self.bin_slot = bin_slot
        self.set_tuned_rf_hz((self.x_start_hi + 0.1 + self.bin_slot * 0.2) * 1e6)
        self.epy_block_0.bin_slot = self.bin_slot

    def get_tuned_rf_hz(self):
        return self.tuned_rf_hz

    def set_tuned_rf_hz(self, tuned_rf_hz):
        self.tuned_rf_hz = tuned_rf_hz

    def get_start_bin(self):
        return self.start_bin

    def set_start_bin(self, start_bin):
        self.start_bin = start_bin

    def get_samp_rate(self):
        return self.samp_rate

    def set_samp_rate(self, samp_rate):
        self.samp_rate = samp_rate
        self.qtgui_vector_sink_f_0_0.set_x_axis(self.x_start_hi, ((self.samp_rate*10**-3)/self.n_bins))

    def get_n_bins(self):
        return self.n_bins

    def set_n_bins(self, n_bins):
        self.n_bins = n_bins
        self.qtgui_vector_sink_f_0_0.set_x_axis(self.x_start_hi, ((self.samp_rate*10**-3)/self.n_bins))

    def get_invert_spectrum(self):
        return self.invert_spectrum

    def set_invert_spectrum(self, invert_spectrum):
        self.invert_spectrum = invert_spectrum
        self._invert_spectrum_callback(self.invert_spectrum)
        self.epy_block_0.invert_spectrum = self.invert_spectrum
        self.epy_block_0_0_0.invert_spectrum = self.invert_spectrum

    def get_gain(self):
        return self.gain

    def set_gain(self, gain):
        self.gain = gain
        self.blocks_multiply_const_vxx_0.set_k(self.gain)

    def get_alpha(self):
        return self.alpha

    def set_alpha(self, alpha):
        self.alpha = alpha
        self.epy_block_0_0_0.alpha = self.alpha




def main(top_block_cls=default, options=None):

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
