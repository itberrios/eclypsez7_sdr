# EclypseZ7 SDR Projects
Projects for the Eclypse Z7 SDR Module. 

The projects in this repo show to setup the Zmod SDR Module with the Eclypse Z7 and build a full Software Defined Receiver pipeline inside of the Zynq7. Prjects 3 and 4 implement a Digital IQ Mixer while projects 5,6, and 7 implement a Polyphase Channelizer.

Each project has a Tutorial on Medium that can be followed for extra guidance.

#### Overview of Each Project
00. [First Eclypse Project](https://github.com/itberrios/eclypsez7_sdr/tree/main/00_first_project)
01. [Zmod SDR Setup](https://github.com/itberrios/eclypsez7_sdr/tree/main/01_zmod_sdr)
02. [Zmod SDR Data Stream](https://github.com/itberrios/eclypsez7_sdr/tree/main/02_raw_sdr_stream)
03. [Transform Eclypse into a Real Software Defined Radio receiver](https://github.com/itberrios/eclypsez7_sdr/tree/main/03_iq_mixer_sdr)
04. [Use the Eclpyse as an advanced SDR with redcued 16 bit I/Q for faster Data Rates and Wider Bandwidth](https://github.com/itberrios/eclypsez7_sdr/tree/main/04_iq_mixer_sdr_16)
05. FM Radio on the Eclpyse
06. Polyphase Channelizer for Multiple simulatenaous FM Radio demodulation
07. Polyphase Channelizer woith


## GNU Radio Usage
This repo has both BOOT files and GNU Radio blocks that enable usage of the EclypseZ7 as a standalone SDR Receiver without using any external tools. There are two different Versions: one for 32 bit streaming and anorther for 16 bit streams. I recommend using the 32 bit version.

**The Eclypse IP Address is set to 192.168.1.10**

### How to setup for GNU Radio
- Copy the "BOOT.bin" file onto an SD Card and load onto the EclpyseZ7 and set jumper to "SD"
- On your computer set your IP address to 192.168.1.## (the last number can be anything from 0-255 except for 10) and the netmask to 255.255.255.0
- Place "<block_name>.py" and "<block_name>.block.yml" in ~/.grc_gnuradio
- Ensure ~/.grc_gnuradio is on PYTHONPATH: export PYTHONPATH="$HOME/.grc_gnuradio:$PYTHONPATH"
- Click "Reload Blocks" in GNU Radio Companion. or start GNU Radio from terminal where you exported the PATH
- You should be able to run the example FM Radio Apps in GNu Radio


#### main GNU Radio Setup (32 bit streaming)
- Main GNU Radio Block (32 bit I/Qstream) --> [Eclypse Z7 UDP](https://github.com/itberrios/eclypsez7_sdr/tree/main/gnuradio_blocks/eclypse_z7_udp)
- [BOOT file](https://github.com/itberrios/eclypsez7_sdr/blob/main/03_iq_mixer_sdr/gnu_radio/vitis_workspace/boot/BOOT.BIN)
- [Example Flowgraph](https://github.com/itberrios/eclypsez7_sdr/blob/main/grc/eclypse_flowgrams/eclypse_sc32_fm_radio/eclpysz7_sc32_fmradio.grc)

#### Alternate GNu Radio Setup (16 bit streaming)
This 16 bit I/Q streaming supports twice the datarate and can over 12 MHz of spectrum across both channels 1 and 2
- Altenate GNU Radio Block (16 bit I/Q stream) --> [Eclpyse Z7 UDP 16 bit](https://github.com/itberrios/eclypsez7_sdr/tree/main/gnuradio_blocks/eclypse_z7_udp_sc16)
- [BOOT file](https://github.com/itberrios/eclypsez7_sdr/blob/main/04_iq_mixer_sdr_16/gnu_radio/vitis_workspace/boot/BOOT.BIN)
- [Example Flowgraph](https://github.com/itberrios/eclypsez7_sdr/blob/main/grc/eclypse_flowgrams/eclypse_sc16_fm_radio/eclpysz7_fm_radio_sc16.py)

