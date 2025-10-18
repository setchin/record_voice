import subprocess
import datetime
import sys
import time
import select
import rospy
import json
import threading
from geometry_msgs.msg import PoseStamped

# ANSI color codes
COLOR_PROMPT = "\033[94m"  # Blue
COLOR_COMMAND = "\033[92m"  # Green
COLOR_OUTPUT = "\033[93m"  # Yellow
COLOR_RESET = "\033[0m"    # Reset

def execute_adb_command(command, print_output=True):
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        stdout_lines = []
        stderr_lines = []
        
        # 实时输出 stdout
        while True:
            output = process.stdout.readline()
            if output == '' and process.poll() is not None:
                break
            if output and print_output:
                print(f"{COLOR_OUTPUT}{output.strip()}{COLOR_RESET}")
            stdout_lines.append(output.strip())
        
        # 检查 stderr
        stderr = process.stderr.read()
        if stderr and print_output:
            print(f"{COLOR_OUTPUT}{stderr.strip()}{COLOR_RESET}")
        stderr_lines.append(stderr.strip())
        
        if process.returncode == 0:
            if print_output:
                print(f"{COLOR_OUTPUT}Command executed successfully.{COLOR_RESET}")
            return True, stdout_lines, stderr_lines
        else:
            if print_output:
                print(f"{COLOR_OUTPUT}Command failed with return code: {process.returncode}{COLOR_RESET}")
            return False, stdout_lines, stderr_lines
    except Exception as e:
        if print_output:
            print(f"{COLOR_OUTPUT}Error executing command: {e}{COLOR_RESET}")
        return False, [], [str(e)]

# New globals to hold poses and state
recorded_poses = []
poses_lock = threading.Lock()
is_recording = False
current_subscriber = None

def pose_callback(msg):
    global recorded_poses, is_recording
    if not is_recording:
        return
    # Extract useful info from PoseStamped
    try:
        entry = {
            'time': msg.header.stamp.to_sec() if hasattr(msg.header, 'stamp') else rospy.get_time(),
            'seq': msg.header.seq if hasattr(msg.header, 'seq') else None,
            'position': {
                'x': msg.pose.position.x,
                'y': msg.pose.position.y,
                'z': msg.pose.position.z
            },
            'orientation': {
                'x': msg.pose.orientation.x,
                'y': msg.pose.orientation.y,
                'z': msg.pose.orientation.z,
                'w': msg.pose.orientation.w
            }
        }
    except Exception:
        # Fallback if message structure differs
        entry = {'time': rospy.get_time(), 'raw': str(msg)}
    with poses_lock:
        recorded_poses.append(entry)

def start_pose_subscription():
    global current_subscriber
    try:
        current_subscriber = rospy.Subscriber('/mavros/local_position/pose', PoseStamped, pose_callback)
        print(f"{COLOR_OUTPUT}Subscribed to /mavros/local_position/pose{COLOR_RESET}")
    except Exception as e:
        print(f"{COLOR_OUTPUT}Failed to subscribe: {e}{COLOR_RESET}")
        current_subscriber = None

def stop_pose_subscription():
    global current_subscriber
    try:
        if current_subscriber is not None:
            current_subscriber.unregister()
            print(f"{COLOR_OUTPUT}Unsubscribed from /mavros/local_position/pose{COLOR_RESET}")
    except Exception as e:
        print(f"{COLOR_OUTPUT}Failed to unsubscribe: {e}{COLOR_RESET}")
    current_subscriber = None

def save_poses_to_file(base_time_str):
    global recorded_poses
    filename = f"./{base_time_str}_poses.json"
    with poses_lock:
        try:
            with open(filename, 'w') as f:
                json.dump(recorded_poses, f, indent=2)
            print(f"{COLOR_COMMAND}Saved {len(recorded_poses)} poses to {filename}{COLOR_RESET}")
        except Exception as e:
            print(f"{COLOR_OUTPUT}Failed to save poses: {e}{COLOR_RESET}")

def delete_pcm_files():
    print(f"{COLOR_COMMAND}Deleting all .pcm files in /data/build/{COLOR_RESET}")
    execute_adb_command(['adb', 'shell', 'rm', '/data/build/*.pcm'])

def monitor_pcm_files():
    print(f"{COLOR_COMMAND}Entering monitor mode for /data/build/*.pcm. Press Enter to check once, or input other commands to exit monitor.{COLOR_RESET}")
    while True:
        # 执行 ls -l 并输出
        print(f"{COLOR_COMMAND}Checking PCM files...{COLOR_RESET}")
        success, stdout, stderr = execute_adb_command(['adb', 'shell', 'ls -l /data/build/*.pcm'])
        if not success and "No such file or directory" in ''.join(stderr):
            print(f"{COLOR_OUTPUT}No PCM files found.{COLOR_RESET}")
        
        # 等待 5 秒，但检查是否有输入
        print(f"{COLOR_PROMPT}Monitoring... Press Enter to check again or input a command (1,2,3,q) to exit monitor:{COLOR_RESET}", end=' ', flush=True)
        ready = select.select([sys.stdin], [], [], 5)  # 等待5秒
        if ready[0]:
            user_input = sys.stdin.readline().strip()
            if user_input:
                return user_input  # 返回输入以处理
            # 如果空输入，继续检查
        # else: 超时，继续循环

# Initialize ROS node (non-blocking, disable default signal handlers since we're using input loop)
rospy.init_node('record_voice_node', anonymous=True, disable_signals=True)

while True:
    prompt = f"{COLOR_PROMPT}Enter:\n1 - Start: Delete PCM files and push start.ini to /data/build/user_cfg.ini\n2 - Stop: Push stop.ini to /data/build/user_cfg.ini\n3 - Pull: Pull /data/build/origin.pcm to local with timestamp\nPress Enter - Monitor PCM files in /data/build\nq - Quit\nYour choice: {COLOR_RESET}"
    user_input = input(prompt).strip()
    
    if user_input == '1':
        print(f"{COLOR_COMMAND}Executing: adb push start.ini /data/build/user_cfg.ini{COLOR_RESET}")
        # Begin recording: subscribe and clear previous poses
        with poses_lock:
            recorded_poses = []
        is_recording = True
        start_pose_subscription()
        delete_pcm_files()  # 在 push start.ini 之前删除 .pcm 文件
        success, _, _ = execute_adb_command(['adb', 'push', 'start.ini', '/data/build/user_cfg.ini'])
        if not success:
            print(f"{COLOR_OUTPUT}Warning: start.ini push failed. Recording state kept until user stops.{COLOR_RESET}")
    
    elif user_input == '2':
        print(f"{COLOR_COMMAND}Executing: adb push stop.ini /data/build/user_cfg.ini{COLOR_RESET}")
        success, _, _ = execute_adb_command(['adb', 'push', 'stop.ini', '/data/build/user_cfg.ini'])
        # Stop recording after issuing stop
        is_recording = False
        stop_pose_subscription()
        if not success:
            print(f"{COLOR_OUTPUT}Warning: stop.ini push failed. Recording already stopped locally.{COLOR_RESET}")
    
    elif user_input == '3':
        time_str = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
        local_path = f"./{time_str}.pcm"
        # Save recorded poses to file when pull starts
        save_poses_to_file(time_str)
        print(f"{COLOR_COMMAND}Executing: adb pull /data/build/origin.pcm {local_path}{COLOR_RESET}")
        execute_adb_command(['adb', 'pull', '/data/build/origin.pcm', local_path])
    
    elif user_input.lower() == 'q':
        print(f"{COLOR_OUTPUT}Exiting the script.{COLOR_RESET}")
        # cleanup subscriber if any
        is_recording = False
        stop_pose_subscription()
        sys.exit(0)
    
    elif user_input == '':
        monitored_input = monitor_pcm_files()
        if monitored_input:  # 如果在监视中输入了东西，处理它
            user_input = monitored_input
            continue  # 重新进入主循环处理
    
    else:
        print(f"{COLOR_OUTPUT}Invalid input. Please enter 1, 2, 3, press Enter for monitor, or 'q' to quit.{COLOR_RESET}")
