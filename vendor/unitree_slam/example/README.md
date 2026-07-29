# unitree_slam_example

### Build examples
```bash
# From /home/unitree/docent
./vendor/unitree_slam/build.sh

# Run only after preparing a safe test area
./vendor/unitree_slam/example/build/keyDemo eth0
```

The build supports both the upstream `unitree_sdk2` CMake package and the
headers/libraries installed directly under `/usr/local`.

### Key bindings

| Key | Action |
|---|---|
| `q` | Start indoor mapping |
| `w` | End mapping and save `/home/unitree/test.pcd` |
| `a` | Relocate with `/home/unitree/test.pcd` |
| `s` | Add the current pose to the task list |
| `d` | Execute the navigation task list |
| `f` | Clear the task list |
| `z` | Pause navigation |
| `x` | Resume navigation |
| other | Stop the SLAM node |

This is an upstream keyboard demo. A `3104` result means the
`slam_operate` RPC call timed out; it is not a map-name or JSON validation
error.
