"""Keys of what a device dock gives a place of its own, as the lab describes a
device (DeviceDescription): actions of drivers (a chopper's rotation, an
analyzer's trace, a stage's jog) and the values those places show."""

TO_HOT, TO_COLD = "to_hot", "to_cold"
START_ROTATION, STOP = "start_rotation", "stop"
CONFIGURE, READ_TRACE = "configure", "read_trace"
WRITE_CALIBRATION = "write_calibration"  # a SIS bias's coefficients into the block
RUNNING = "running"  # what a chopper reads: whether it rotates

# A translation stage: its jog and zero (STOP stops it too), where it is and
# whether it moves, how it moves
JOG, ZERO = "jog", "zero"
POSITION, MOVING = "position", "moving"
SPEED, ACCELERATION = "speed", "acceleration"
DIRECTION = "direction"  # the argument of JOG: +1 forward, -1 back
