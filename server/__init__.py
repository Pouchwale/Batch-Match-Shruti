# One BLAS thread: numpy's OpenBLAS otherwise reserves buffers for every CPU (about 500 MB on a 16-CPU PC) that this
# app never uses — it does no heavy matrix maths. Must be set before numpy is imported, so it lives here.
import os

for _v in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ.setdefault(_v, '1')
