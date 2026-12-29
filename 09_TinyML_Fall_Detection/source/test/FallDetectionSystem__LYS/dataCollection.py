"""
IMU Batch Data Collector - Using Your Working 10-Second Method
This reuses your proven collection code and just adds a loop for multiple samples
"""

import asyncio
from bleak import BleakScanner, BleakClient
import csv
from datetime import datetime
import os
import sys
import time

# ============== Configuration ==============
DEVICE_NAME = "MyFallDetector"
SERVICE_UUID = "19B10010-E8F2-537E-4F6C-D104768A1214"
CHARACTERISTIC_UUID = "19B10011-E8F2-537E-4F6C-D104768A1214"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPT_DIR, "imu_dataset")

# ============== Data Collector (YOUR WORKING CODE) ==============
class IMUDataCollector6Axis:
    def __init__(self, label="unknown"):
        self.label = label
        self.data = []
        self.is_collecting = True
        
    def callback(self, sender, data):
        if not self.is_collecting:
            return
            
        try:
            data_str = data.decode('utf-8').strip()
            values = data_str.split(',')
            
            if len(values) == 6:
                aX, aY, aZ, gX, gY, gZ = [float(v) for v in values]
                timestamp = datetime.now().timestamp()
                self.data.append((timestamp, aX, aY, aZ, gX, gY, gZ))
                
                if len(self.data) % 50 == 0:
                    print(f"\rSamples: {len(self.data)}", end="", flush=True)
        except Exception as e:
            print(f"\nParse error: {e}")
    
    def stop(self):
        self.is_collecting = False
    
    def save(self, sample_num):
        if not self.data:
            print("\nNo data to save")
            return None
            
        os.makedirs(DATA_DIR, exist_ok=True)
        filename = os.path.join(DATA_DIR, f"{self.label}_{sample_num:03d}.csv")
        
        with open(filename, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['timestamp', 'aX', 'aY', 'aZ', 'gX', 'gY', 'gZ', 'label'])
            for row in self.data:
                writer.writerow(list(row) + [self.label])
        
        duration = self.data[-1][0] - self.data[0][0]
        print(f"\n✓ Saved: {filename}")
        print(f"  Samples: {len(self.data)} | Duration: {duration:.2f}s")
        
        return filename

# ============== Fixed Duration Collection (YOUR WORKING CODE) ==============
async def collect_one_sample_fixed_duration(label, sample_num, duration=5):
    """Collect ONE sample with fixed duration - THIS IS YOUR WORKING METHOD"""
    
    print(f"\n  Sample {sample_num}: Connecting...")
    
    # Scan for device
    device = await BleakScanner.find_device_by_name(DEVICE_NAME)
    if not device:
        print(f"  ✗ Device '{DEVICE_NAME}' not found")
        return False
    
    try:
        async with BleakClient(device) as client:
            print(f"  ✓ Connected")
            
            collector = IMUDataCollector6Axis(label)
            
            await client.start_notify(CHARACTERISTIC_UUID, collector.callback)
            print(f"  ✓ Notifications enabled")
            
            # Countdown
            print(f"\n  Prepare to perform '{label}' in...")
            for i in range(3, 0, -1):
                print(f"    {i}...")
                await asyncio.sleep(1)
            
            print(f"\n  >>> START: Perform '{label}' NOW <<<")
            print(f"  Recording for {duration} seconds...")
            
            # Record for fixed duration (THIS IS YOUR WORKING METHOD)
            await asyncio.sleep(duration)
            
            collector.stop()
            await client.stop_notify(CHARACTERISTIC_UUID)
            
            print(f"\n  >>> STOP: Recording finished <<<")
            
            # Save data
            filename = collector.save(sample_num)
            
            if filename and len(collector.data) > 10:
                print(f"  ✓ Success! {len(collector.data)} samples collected")
                return True
            else:
                print(f"  ✗ Too few samples: {len(collector.data)}")
                return False
            
    except Exception as e:
        print(f"  ✗ Error: {e}")
        return False

# ============== Batch Collection ==============
async def batch_collect(label, target_samples=30, duration=5):
    """
    Collect multiple samples using the fixed-duration method
    Each sample: countdown 3s → record for {duration}s
    """
    print(f"\n{'='*60}")
    print(f"BATCH COLLECTION: {label}")
    print(f"Target: {target_samples} samples")
    print(f"Duration per sample: {duration} seconds")
    print(f"{'='*60}")
    
    print(f"\nInstructions:")
    print(f"  1. After the countdown, perform the action ONCE")
    print(f"  2. Wait for the recording to finish")
    print(f"  3. Reset position and press Enter for next sample")
    print(f"\nThe script will handle recording and saving automatically.\n")
    
    collected = 0
    failed = 0
    sample_num = 1
    
    while collected < target_samples:
        print(f"\n{'─'*40}")
        print(f"Sample {collected + 1}/{target_samples}")
        
        input("Press Enter when ready to start...")
        
        success = await collect_one_sample_fixed_duration(label, sample_num, duration)
        
        if success:
            collected += 1
            sample_num += 1
            print(f"\n  ✓ Progress: {collected}/{target_samples} completed")
        else:
            failed += 1
            print(f"\n  ✗ Failed: {failed} attempt(s)")
            if failed > 3:
                print("  Too many failures. Check board connection.")
                response = input("  Continue? (y/n): ").strip().lower()
                if response != 'y':
                    break
                failed = 0
    
    print(f"\n{'='*60}")
    print(f"Batch collection complete!")
    print(f"  Successful: {collected}/{target_samples}")
    print(f"  Location: {os.path.abspath(DATA_DIR)}")
    print(f"{'='*60}")

# ============== Quick Test ==============
async def quick_test():
    """Test one sample with fixed duration"""
    print(f"\n{'='*60}")
    print(f"QUICK TEST - One {5}-second sample")
    print(f"{'='*60}")
    
    label = input("Action name (e.g., standing_still): ").strip()
    if not label:
        label = "test"
    
    duration = int(input("Duration in seconds (e.g., 5): ").strip() or "5")
    
    success = await collect_one_sample_fixed_duration(label, 1, duration)
    
    if success:
        print(f"\n✓ Test successful! Batch collection is ready.")
    else:
        print(f"\n✗ Test failed. Check board connection and Arduino code.")

# ============== Guided Collection ==============
async def guided_collection():
    """Guide user through collecting a complete dataset"""
    
    print("\n" + "="*60)
    print("GUIDED DATASET COLLECTION")
    print("This uses your working 5-second recording method")
    print("="*60)
    
    # Collection plan
    plan = [
        ("standing_still", 10, 5, "Stand completely still - 5 seconds"),
        ("sitting_still", 10, 5, "Sit completely still - 5 seconds"),
        ("sitting_down", 30, 5, "Stand → sit (action takes ~3-4 seconds)"),
        ("standing_up", 30, 5, "Sit → stand (action takes ~3-4 seconds)"),
        ("walking_5steps", 17, 5, "Walk 5-10 steps within 5 seconds"),
        # Fall-like actions (confusion cases)
        ("squatting", 20, 4, "Squat down to pick something"),
        ("bending", 20, 3, "Bend over"),
        # FALLS (different cases)
        ("fall_forward", 20, 4, "Fall forward onto mat"),
        ("fall_backward", 20, 4, "Fall backward onto mat"),
        ("fall_left", 20, 4, "Fall to left side"),
        ("fall_right", 20, 4, "Fall to right side"),
    ]
    
    results = {}
    
    for action, target, duration, description in plan:
        print(f"\n{'#'*60}")
        print(f"NEXT ACTION: {action}")
        print(f"Description: {description}")
        print(f"Target: {target} samples - Duration: {duration}s each")
        print(f"{'#'*60}")
        
        response = input(f"\nReady to collect '{action}'? (y/n/skip): ").strip().lower()
        
        if response == 'skip':
            continue
        elif response != 'y':
            print("Skipping...")
            continue
        
        await batch_collect(action, target, duration)
    
    print("\n" + "="*60)
    print("COLLECTION COMPLETE!")
    print(f"Data saved in: {os.path.abspath(DATA_DIR)}")
    print("="*60)

# ============== Main ==============
async def main():
    print("\n" + "="*60)
    print("IMU BATCH DATA COLLECTOR")
    print("Using Fixed-Duration Method (Proven to Work)")
    print("="*60)
    print("\nModes:")
    print("  1. Batch Collection - Same action, many samples")
    print("  2. Guided Collection - Complete dataset")
    print("  3. Quick Test - Verify one sample")
    
    mode = input("\nSelect (1/2/3): ").strip()
    
    if mode == "1":
        label = input("Action name (e.g., sitting_down): ").strip()
        if not label:
            print("Action name required")
            return
        target = int(input("Number of samples (e.g., 30): ").strip() or "30")
        duration = int(input("Duration per sample in seconds (e.g., 5): ").strip() or "5")
        await batch_collect(label, target, duration)
    
    elif mode == "2":
        await guided_collection()
    
    else:
        await quick_test()

if __name__ == "__main__":
    asyncio.run(main())