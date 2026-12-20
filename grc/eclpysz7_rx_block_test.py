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
from gnuradio import eng_notation
from gnuradio import gr
from gnuradio.filter import firdes
from gnuradio.fft import window
import sys
import signal
from PyQt5 import Qt
from argparse import ArgumentParser
from gnuradio.eng_arg import eng_float, intx
import eclypse_z7_udp
import sip



class eclpysz7_rx_block_test(gr.top_block, Qt.QWidget):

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

        self.settings = Qt.QSettings("GNU Radio", "eclpysz7_rx_block_test")

        try:
            geometry = self.settings.value("geometry")
            if geometry:
                self.restoreGeometry(geometry)
        except BaseException as exc:
            print(f"Qt GUI: Could not restore geometry: {str(exc)}", file=sys.stderr)

        ##################################################
        # Variables
        ##################################################
        self.fir_decimation_factor = fir_decimation_factor = 5/6
        self.cic_decimation = cic_decimation = 16
        self.base_samp_rate = base_samp_rate = 122.88e6
        self.samp_rate = samp_rate = (base_samp_rate/cic_decimation)*fir_decimation_factor
        self.freq = freq = 95.9e6
        self.Current_Sample_Rate = Current_Sample_Rate = samp_rate

        ##################################################
        # Blocks
        ##################################################

        self._freq_range = qtgui.Range(87e6, 108e6, 100e3, 95.9e6, 200)
        self._freq_win = qtgui.RangeWidget(self._freq_range, self.set_freq, "'freq'", "counter_slider", float, QtCore.Qt.Horizontal)
        self.top_grid_layout.addWidget(self._freq_win, 0, 1, 2, 2)
        for r in range(0, 2):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(1, 3):
            self.top_grid_layout.setColumnStretch(c, 1)
        # Create the options list
        self._cic_decimation_options = [16, 32, 64, 128, 256, 512, 1024]
        # Create the labels list
        self._cic_decimation_labels = ['16', '32', '64', '128', '256', '512', '1024']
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
        self.top_grid_layout.addWidget(self._cic_decimation_tool_bar, 0, 4, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(4, 5):
            self.top_grid_layout.setColumnStretch(c, 1)
        self.qtgui_freq_sink_x_0 = qtgui.freq_sink_c(
            1024, #size
            window.WIN_BLACKMAN_hARRIS, #wintype
            0, #fc
            samp_rate, #bw
            "", #name
            1,
            None # parent
        )
        self.qtgui_freq_sink_x_0.set_update_time(0.10)
        self.qtgui_freq_sink_x_0.set_y_axis((-140), 10)
        self.qtgui_freq_sink_x_0.set_y_label('Relative Gain', 'dB')
        self.qtgui_freq_sink_x_0.set_trigger_mode(qtgui.TRIG_MODE_FREE, 0.0, 0, "")
        self.qtgui_freq_sink_x_0.enable_autoscale(False)
        self.qtgui_freq_sink_x_0.enable_grid(False)
        self.qtgui_freq_sink_x_0.set_fft_average(1.0)
        self.qtgui_freq_sink_x_0.enable_axis_labels(True)
        self.qtgui_freq_sink_x_0.enable_control_panel(True)
        self.qtgui_freq_sink_x_0.set_fft_window_normalized(False)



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
        self.top_layout.addWidget(self._qtgui_freq_sink_x_0_win)
        self.eclypse_z7_udp_source_0 = eclypse_z7_udp.udp_source(
            board_ip="192.168.1.10",
            ctrl_port=5002,
            data_port=5001,
            channel_mode='ch2',
            freq=freq,
            cic_decim=cic_decimation,
            digital_gain=1.0,
            auto_conjugate=True,
            payload_big_endian=False,
            enable_ctrl=True,
        )
        self._Current_Sample_Rate_tool_bar = Qt.QToolBar(self)

        if None:
            self._Current_Sample_Rate_formatter = None
        else:
            self._Current_Sample_Rate_formatter = lambda x: eng_notation.num_to_str(x)

        self._Current_Sample_Rate_tool_bar.addWidget(Qt.QLabel("<b>Current Sample Rate: </b>"))
        self._Current_Sample_Rate_label = Qt.QLabel(str(self._Current_Sample_Rate_formatter(self.Current_Sample_Rate)))
        self._Current_Sample_Rate_tool_bar.addWidget(self._Current_Sample_Rate_label)
        self.top_grid_layout.addWidget(self._Current_Sample_Rate_tool_bar, 0, 5, 1, 1)
        for r in range(0, 1):
            self.top_grid_layout.setRowStretch(r, 1)
        for c in range(5, 6):
            self.top_grid_layout.setColumnStretch(c, 1)


        ##################################################
        # Connections
        ##################################################
        self.connect((self.eclypse_z7_udp_source_0, 0), (self.qtgui_freq_sink_x_0, 0))


    def closeEvent(self, event):
        self.settings = Qt.QSettings("GNU Radio", "eclpysz7_rx_block_test")
        self.settings.setValue("geometry", self.saveGeometry())
        self.stop()
        self.wait()

        event.accept()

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
        self.eclypse_z7_udp_source_0.set_cic_decim(self.cic_decimation)

    def get_base_samp_rate(self):
        return self.base_samp_rate

    def set_base_samp_rate(self, base_samp_rate):
        self.base_samp_rate = base_samp_rate
        self.set_samp_rate((self.base_samp_rate/self.cic_decimation)*self.fir_decimation_factor)

    def get_samp_rate(self):
        return self.samp_rate

    def set_samp_rate(self, samp_rate):
        self.samp_rate = samp_rate
        self.set_Current_Sample_Rate(self.samp_rate)
        self.qtgui_freq_sink_x_0.set_frequency_range(0, self.samp_rate)

    def get_freq(self):
        return self.freq

    def set_freq(self, freq):
        self.freq = freq
        self.eclypse_z7_udp_source_0.set_freq(self.freq)

    def get_Current_Sample_Rate(self):
        return self.Current_Sample_Rate

    def set_Current_Sample_Rate(self, Current_Sample_Rate):
        self.Current_Sample_Rate = Current_Sample_Rate
        Qt.QMetaObject.invokeMethod(self._Current_Sample_Rate_label, "setText", Qt.Q_ARG("QString", str(self._Current_Sample_Rate_formatter(self.Current_Sample_Rate))))




def main(top_block_cls=eclpysz7_rx_block_test, options=None):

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
