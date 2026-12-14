#!/usr/bin/env python3
"""Export ARM layout constants using only the camera translation unit include paths and flags."""
import json
import shlex
import subprocess
import sys
import struct
import tempfile
from pathlib import Path

FIELDS = dict(
    command='VIDIOC_MSM_SENSOR_INIT_CFG', probe='CFG_SINIT_PROBE',
    init_len='sizeof(struct sensor_init_cfg_data)',
    init_setting='OFF(sensor_init_cfg_data, cfg.setting)',
    slave_len='sizeof(struct msm_camera_sensor_slave_info)',
    camera_id='OFF(msm_camera_sensor_slave_info, camera_id)',
    slave_power='OFF(msm_camera_sensor_slave_info, power_setting_array)',
    power_len='sizeof(struct msm_sensor_power_setting_array)',
    power_ptr='OFF(msm_sensor_power_setting_array, power_setting)',
    power_size='OFF(msm_sensor_power_setting_array, size)',
    step_len='sizeof(struct msm_sensor_power_setting)',
    step_val='OFF(msm_sensor_power_setting, seq_val)',
    vreg_len='sizeof(struct camera_vreg_t)', vreg_type='OFF(camera_vreg_t, type)',
    reg='SENSOR_VREG', cam_vdig='CAM_VDIG', cam_vio='CAM_VIO',
    cam_vaf='CAM_VAF', cam_vana='CAM_VANA',
    ops='OFF(v4l2_subdev, ops)', fh='OFF(file, private_data)',
    vdev='OFF(video_device, dev)', priv='OFF(v4l2_subdev, dev_priv)')


def layout(build, old):
    driver = 'drivers/media/platform/msm/' + ('camera' if old else 'camera_v2') + '/sensor'
    cmd = (build/driver/'.msm_sensor_init.o.cmd').read_text().splitlines()[0]
    args = shlex.split(cmd.split(':=', 1)[1])
    root = Path(args[-1]).parent
    assert str(root).endswith(driver) and root.is_dir()
    opts = []
    take_next = False
    flags = ('-I', '-D', '-m', '-fno-short-enums', '-fshort-enums', '-nostdinc', '-std=')
    for arg in args:
        if take_next or arg.startswith(flags):
            opts.append(arg)
            take_next = False
        elif arg in ('-include', '-isystem'):
            opts.append(arg)
            take_next = True
    fields = dict(FIELDS)
    assert not take_next
    if not old:
        fields.update(done='CFG_SINIT_PROBE_DONE', wait='CFG_SINIT_PROBE_WAIT_DONE',
                      entity='OFF(sensor_init_cfg_data, entity_name)',
                      info='OFF(sensor_init_cfg_data, probed_info)',
                      status='OFF(msm_sensor_init_t, module_init_status)',
                      waitqueue='OFF(msm_sensor_init_t, state_wait)')
    lines = (root/'msm_sensor_init.c').read_text().splitlines()
    text = '\n'.join(row for row in lines if row.startswith('#include'))
    text += '\n#define OFF(t, f) __builtin_offsetof(struct t, f)\n'
    text += 'const unsigned int layout[] __attribute__((section(".audit"))) = {\n'
    text += ',\n'.join(fields.values()) + '\n};\n'
    with tempfile.TemporaryDirectory() as tmp:
        obj, data = Path(tmp)/'probe.o', Path(tmp)/'layout.bin'
        subprocess.run(['arm-eabi-gcc', *opts, '-O2', '-I'+str(root), '-x', 'c', '-c', '-', '-o', str(obj)],
                       input=text, text=True, cwd=build, check=True)
        subprocess.run(['arm-eabi-objcopy', '-O', 'binary', '-j', '.audit',
                        str(obj), str(data)], check=True)
        values = struct.unpack('<'+'I'*len(fields), data.read_bytes())
    return dict(zip(fields, values))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('expected Samsung 3.4 and JACTIVE 3.10 Kbuild directories')
    if not __debug__:
        raise RuntimeError('assertions required')
    print(json.dumps({key: layout(Path(path).resolve(), key == 's34')
                      for key, path in zip(['s34', 's310'], sys.argv[1:])}, indent=2))
