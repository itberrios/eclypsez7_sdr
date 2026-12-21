# this module will be imported in the into your flowgraph

def get_freqeuncy(nyquist_zone, base_freqeuncy, nyquist_freq=61.44e6):
    """ Obtains relative freqeuncy in desired Nyquist Zone"""
    
    freq = None
    if ((nyquist_zone % 2) == 0):
        # even Nyquist Zone is flipped
        freq = (nyquist_zone*nyquist_freq) - base_freqeuncy
    else:
        # odd Nyquist Zone is not flipped
        freq = ((nyquist_zone - 1)*nyquist_freq) + base_freqeuncy

    return freq


def get_base_freqeuncy(nyquist_zone, freq, nyquist_freq=61.44e6):
    """ Obtains relative freqeuncy in desired Nyquist Zone"""
    
    base_freqeuncy = None
    if ((nyquist_zone % 2) == 0):
        # even Nyquist Zone is flipped
        base_freqeuncy = (nyquist_zone*nyquist_freq) - freq
    else:
        # odd Nyquist Zone is not flipped
        base_freqeuncy = freq - ((nyquist_zone - 1)*nyquist_freq)

    return base_freqeuncy
