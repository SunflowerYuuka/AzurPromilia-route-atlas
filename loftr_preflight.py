"""Private interpreter only: exercise Tk, the offline checkpoint and real kernels."""
import os
import sys


def main():
    external = bool(os.environ.get('AZUR_LOFTR_EXTERNAL_SITE'))
    if (sys.implementation.name != 'cpython' or sys.maxsize <= 2**32 or
            (sys.version_info < (3, 10) if external else sys.version_info[:3] != (3, 12, 10))):
        raise RuntimeError('需要 x64 CPython（私有版 3.12.10，受信任的外部环境 3.10+）')
    from PIL import Image, ImageTk
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    # Exercise Pillow's native Tk bridge, not just module availability.
    photo = ImageTk.PhotoImage(Image.new('RGB', (2, 2)), master=root)
    del photo
    root.destroy()

    import numpy as np
    from dense_verify import DenseVerifier
    mode = os.environ['AZUR_LOFTR_DEVICE']
    if mode not in {'cuda', 'cpu'}:
        raise ValueError('未知的 LoFTR 设备')
    verifier = DenseVerifier(os.environ['AZUR_LOFTR_WEIGHTS'], mode)
    # Same dimensions, grayscale input and dtype as navigation. Copying model
    # outputs back to NumPy also synchronizes CUDA (driver/kernel failures).
    rng = np.random.default_rng(0)
    verifier._match(rng.integers(0, 256, (192, 192), dtype=np.uint8),
                    rng.integers(0, 256, (224, 224), dtype=np.uint8))


if __name__ == '__main__':
    main()
