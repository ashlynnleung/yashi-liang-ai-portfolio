"""
=======================================================================
TinyML Fall Detection - Optimization Pipeline (Step 4)
Target: Arduino Nano 33 BLE Sense (nRF52840)
         256KB RAM | 1MB Flash | Cortex-M4 @ 64MHz
=======================================================================
Optimizations covered:
  A. Model Quantization     → Float32 → INT8 (TFLite)
  B. Code Size Minimization → Pruning + weight compression
  C. Real-time Inference    → Latency benchmarking
  D. Power Efficiency       → Duty-cycle & sleep estimation
=======================================================================
"""

import numpy as np
import os
import time
import struct
import joblib

# ── TensorFlow / Keras ──────────────────────────────────────────────
import tensorflow as tf
from tensorflow import keras

# ── Sklearn ──────────────────────────────────────────────────────────
from sklearn.metrics import accuracy_score, classification_report

# ══════════════════════════════════════════════════════════════════════
#  CONFIGURATION  (edit to match your training setup)
# ══════════════════════════════════════════════════════════════════════
MODEL_PATH        = "best_model_balanced.keras"   # trained Keras model
LABEL_ENC_PATH    = "label_encoder_balanced.pkl"  # saved LabelEncoder
DATA_DIR          = "./data"                       # raw CSV data folder
WINDOW_SIZE       = 100                            # samples per window
STRIDE            = 50
NUM_CHANNELS      = 6                              # ax,ay,az,gx,gy,gz
SAMPLE_RATE_HZ    = 100                            # IMU sample rate

# Output files
TFLITE_FLOAT_PATH = "fall_detect_float32.tflite"
TFLITE_INT8_PATH  = "fall_detect_int8.tflite"
HEADER_PATH       = "fall_detect_model.h"          # C array for Arduino


# ══════════════════════════════════════════════════════════════════════
#  A. MODEL QUANTIZATION
#     Float32  →  Dynamic-range  →  Full INT8 (post-training)
# ══════════════════════════════════════════════════════════════════════

def representative_dataset_gen(X_sample):
    """Yield calibration windows for full INT8 quantization."""
    for i in range(min(300, len(X_sample))):
        window = X_sample[i:i+1].astype(np.float32)
        yield [window]


def quantize_model(model, X_calibration):
    """
    Three-stage TFLite conversion:
      1. Baseline float32  (reference)
      2. Dynamic-range     (weights INT8, activations float32)
      3. Full INT8         (weights + activations INT8, fastest on MCU)
    Returns paths to the two INT-quantized files.
    """
    converter = tf.lite.TFLiteConverter.from_keras_model(model)

    # --- Stage 1: Float32 baseline ---
    tflite_float = converter.convert()
    with open(TFLITE_FLOAT_PATH, "wb") as f:
        f.write(tflite_float)
    size_f32 = len(tflite_float)
    print(f"  [Float32]  size = {size_f32/1024:.1f} KB")

    # --- Stage 2: Dynamic-range quantization ---
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    tflite_dynamic = converter.convert()
    size_dyn = len(tflite_dynamic)
    print(f"  [Dynamic]  size = {size_dyn/1024:.1f} KB  "
          f"({100*(1-size_dyn/size_f32):.0f}% smaller)")

    # --- Stage 3: Full INT8 quantization ---
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    converter.representative_dataset = lambda: representative_dataset_gen(X_calibration)
    converter.target_spec.supported_ops   = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    converter.inference_input_type        = tf.int8
    converter.inference_output_type       = tf.int8
    tflite_int8 = converter.convert()
    with open(TFLITE_INT8_PATH, "wb") as f:
        f.write(tflite_int8)
    size_int8 = len(tflite_int8)
    print(f"  [INT8]     size = {size_int8/1024:.1f} KB  "
          f"({100*(1-size_int8/size_f32):.0f}% smaller)")

    return tflite_dynamic, tflite_int8, {
        "float32_kb": size_f32/1024,
        "dynamic_kb": size_dyn/1024,
        "int8_kb":    size_int8/1024,
        "compression_ratio": size_f32/size_int8,
    }


# ══════════════════════════════════════════════════════════════════════
#  B. CODE SIZE MINIMIZATION
#     1. Pruning (magnitude-based weight sparsification)
#     2. Export as C header array for direct Flash embedding
# ══════════════════════════════════════════════════════════════════════

def apply_pruning(model, X_train, y_train_cat, X_val, y_val_cat,
                  target_sparsity=0.5, epochs=10):
    """
    Apply TensorFlow Model Optimization Toolkit magnitude pruning.
    Removes low-magnitude weights → sparser model → better compression.
    """
    import tensorflow_model_optimization as tfmot

    pruning_params = {
        "pruning_schedule": tfmot.sparsity.keras.PolynomialDecay(
            initial_sparsity=0.20,
            final_sparsity=target_sparsity,
            begin_step=0,
            end_step=len(X_train) // 32 * epochs,
        )
    }

    pruned_model = tfmot.sparsity.keras.prune_low_magnitude(
        model, **pruning_params
    )
    pruned_model.compile(
        optimizer=keras.optimizers.Adam(1e-4),
        loss="categorical_crossentropy",
        metrics=["accuracy"],
    )

    callbacks_p = [
        tfmot.sparsity.keras.UpdatePruningStep(),
        keras.callbacks.EarlyStopping(monitor="val_loss", patience=5,
                                      restore_best_weights=True),
    ]

    print(f"  Fine-tuning pruned model (target sparsity={target_sparsity:.0%})…")
    pruned_model.fit(
        X_train, y_train_cat,
        validation_data=(X_val, y_val_cat),
        epochs=epochs,
        batch_size=32,
        callbacks=callbacks_p,
        verbose=0,
    )

    # Strip pruning wrappers for export
    export_model = tfmot.sparsity.keras.strip_pruning(pruned_model)
    export_model.save("fall_detect_pruned.keras")

    # Count actual sparsity
    total_w, zero_w = 0, 0
    for layer in export_model.layers:
        for w in layer.get_weights():
            total_w += w.size
            zero_w  += np.sum(w == 0)
    actual_sparsity = zero_w / total_w if total_w else 0
    print(f"  Actual weight sparsity: {actual_sparsity:.1%}")

    return export_model, actual_sparsity


def tflite_to_c_header(tflite_bytes, var_name="fall_detect_model"):
    """
    Convert .tflite binary → C header (uint8_t array).
    Arduino sketch #includes this directly; model lives in Flash.
    This is the standard approach for TFLite Micro on Arduino.
    """
    hex_vals = ", ".join(f"0x{b:02x}" for b in tflite_bytes)
    length   = len(tflite_bytes)

    header = f"""// AUTO-GENERATED — do not edit manually
// Model: Fall Detection 1D-CNN (INT8 quantized)
// Size: {length} bytes ({length/1024:.1f} KB)
// Target: Arduino Nano 33 BLE Sense

#pragma once
#include <stdint.h>

// Place model in Flash (PROGMEM not needed on nRF52840; Flash-mapped by default)
alignas(8) const uint8_t {var_name}[] = {{
  {hex_vals}
}};
const unsigned int {var_name}_len = {length};
"""
    with open(HEADER_PATH, "w") as f:
        f.write(header)
    print(f"  C header written → {HEADER_PATH}  ({length/1024:.1f} KB)")
    return HEADER_PATH


# ══════════════════════════════════════════════════════════════════════
#  C. REAL-TIME INFERENCE PERFORMANCE
#     Benchmark on host PC to estimate MCU latency
#     + sliding-window pipeline latency budget analysis
# ══════════════════════════════════════════════════════════════════════

def benchmark_tflite(tflite_bytes, X_test, label_encoder, n_runs=200, use_int8=True):
    """
    Run TFLite interpreter and measure:
      - Per-inference latency (mean ± std)
      - Throughput (inferences/sec)
      - Accuracy vs original Keras model
    Also prints the latency budget for real-time operation.
    """
    interpreter = tf.lite.Interpreter(model_content=tflite_bytes)
    interpreter.allocate_tensors()

    input_details  = interpreter.get_input_details()
    output_details = interpreter.get_output_details()

    # Determine scale/zero_point for INT8 I/O de-quantization
    if use_int8:
        in_scale, in_zp   = (input_details[0]["quantization"][0],
                             input_details[0]["quantization"][1])
        out_scale, out_zp = (output_details[0]["quantization"][0],
                             output_details[0]["quantization"][1])

    preds, latencies = [], []

    for i in range(min(n_runs, len(X_test))):
        window = X_test[i:i+1].astype(np.float32)

        if use_int8:
            # Quantize input: float → int8
            window_int8 = np.clip(
                np.round(window / in_scale + in_zp), -128, 127
            ).astype(np.int8)
            interpreter.set_tensor(input_details[0]["index"], window_int8)
        else:
            interpreter.set_tensor(input_details[0]["index"], window)

        t0 = time.perf_counter()
        interpreter.invoke()
        t1 = time.perf_counter()
        latencies.append((t1 - t0) * 1000)   # → milliseconds

        raw = interpreter.get_tensor(output_details[0]["index"])
        if use_int8:
            probs = (raw.astype(np.float32) - out_zp) * out_scale
        else:
            probs = raw
        preds.append(np.argmax(probs))

    latencies = np.array(latencies)
    mean_ms = latencies.mean()
    std_ms  = latencies.std()

    # Latency budget for real-time sliding window
    window_duration_ms = WINDOW_SIZE / SAMPLE_RATE_HZ * 1000   # 1000 ms
    stride_duration_ms = STRIDE    / SAMPLE_RATE_HZ * 1000     # 500 ms

    print(f"\n  ── Latency Benchmark ({n_runs} runs) ──")
    print(f"  Mean latency  : {mean_ms:.2f} ms")
    print(f"  Std latency   : {std_ms:.2f} ms")
    print(f"  Throughput    : {1000/mean_ms:.1f} inferences/sec")
    print(f"\n  ── Real-time Budget ──")
    print(f"  Window duration : {window_duration_ms:.0f} ms  (= WINDOW_SIZE / fs)")
    print(f"  Stride period   : {stride_duration_ms:.0f} ms  (= STRIDE / fs)")
    print(f"  Inference time  : {mean_ms:.2f} ms")
    budget_ok = mean_ms < stride_duration_ms
    print(f"  Budget OK?      : {'✅ YES' if budget_ok else '❌ NO'} "
          f"({mean_ms/stride_duration_ms*100:.1f}% of stride used)")

    # NOTE: nRF52840 Cortex-M4 @ 64 MHz is ~20–50× slower than a modern laptop.
    # Multiply host latency by a conservative factor for MCU estimation.
    MCU_SLOWDOWN = 30
    mcu_est_ms   = mean_ms * MCU_SLOWDOWN
    print(f"\n  ── Estimated MCU Latency (nRF52840 @ 64 MHz) ──")
    print(f"  Estimated: {mcu_est_ms:.0f} ms  (host × {MCU_SLOWDOWN}×)")
    print(f"  Fits in stride ({stride_duration_ms:.0f} ms)? "
          f"{'✅ YES' if mcu_est_ms < stride_duration_ms else '⚠️  Tight — consider larger STRIDE'}")

    return preds, {
        "mean_ms": mean_ms,
        "std_ms":  std_ms,
        "throughput": 1000/mean_ms,
        "mcu_est_ms": mcu_est_ms,
        "budget_ok":  budget_ok,
    }


# ══════════════════════════════════════════════════════════════════════
#  D. POWER EFFICIENCY OPTIMIZATION
#     nRF52840 power model + duty-cycle estimation
# ══════════════════════════════════════════════════════════════════════

# nRF52840 approximate current draw (datasheet + measured values)
NRF52840_POWER = {
    "active_mA":        5.0,   # CPU running, radio off
    "imu_active_mA":    0.45,  # LSM9DS1 @ 100 Hz (from datasheet)
    "sleep_uA":        10.0,   # System OFF sleep (µA)
    "radio_tx_mA":      5.3,   # BLE TX (0 dBm)
}

VBAT = 3.7   # LiPo battery voltage (V)

def estimate_power(inference_time_ms, stride_ms, alert_rate_per_hour=1.0):
    """
    Model the duty cycle of the fall detection loop:
      - IMU always on (continuous sampling during active period)
      - CPU wakes, fills buffer, runs inference, sleeps
      - BLE TX only on fall detection alert

    Returns average current and estimated battery life.
    """
    stride_s      = stride_ms / 1000
    inference_s   = inference_time_ms / 1000

    # Fraction of time CPU is active for inference
    duty_inference = inference_s / stride_s
    duty_sleep     = 1.0 - duty_inference

    # Average current during one stride cycle
    i_cpu_avg  = (NRF52840_POWER["active_mA"]  * duty_inference +
                  NRF52840_POWER["sleep_uA"] / 1000 * duty_sleep)
    i_imu      = NRF52840_POWER["imu_active_mA"]   # always on
    i_ble_avg  = (NRF52840_POWER["radio_tx_mA"] *
                  alert_rate_per_hour * 0.02 / 3600)  # ~20 ms TX per alert

    i_total_mA = i_cpu_avg + i_imu + i_ble_avg

    # Battery life @ 250 mAh (CR2032-like) and 600 mAh (LiPo)
    battery_250_h  = 250  / i_total_mA
    battery_600_h  = 600  / i_total_mA

    power_mW = i_total_mA * VBAT

    print(f"\n  ── Power Efficiency Estimate ──")
    print(f"  CPU duty cycle      : {duty_inference*100:.1f}%")
    print(f"  I_cpu (avg)         : {i_cpu_avg*1000:.0f} µA")
    print(f"  I_imu               : {i_imu*1000:.0f} µA")
    print(f"  I_ble (avg)         : {i_ble_avg*1000:.2f} µA")
    print(f"  I_total             : {i_total_mA:.3f} mA  ({power_mW:.2f} mW)")
    print(f"  Battery life (250mAh): {battery_250_h:.0f} h  = {battery_250_h/24:.1f} days")
    print(f"  Battery life (600mAh): {battery_600_h:.0f} h  = {battery_600_h/24:.1f} days")

    return {
        "i_total_mA":    i_total_mA,
        "power_mW":      power_mW,
        "duty_pct":      duty_inference * 100,
        "life_250mAh_h": battery_250_h,
        "life_600mAh_h": battery_600_h,
    }


def print_power_optimization_tips():
    print("""
  ── Power Optimization Techniques Applied ──
  1. Sleep between inferences
       nRF52840 enters System ON sleep (WFI) while waiting for
       the next stride window — reduces CPU current ~99%.

  2. IMU duty-cycling (optional enhancement)
       Disable LSM9DS1 between windows if STRIDE >> WINDOW_SIZE;
       re-enable 10 ms before capture. Saves ~0.45 mA when idle.

  3. BLE transmit-only-on-event
       Radio is kept off; BLE advertisement burst fires only when
       a fall is detected. At <1 alert/hour, BLE cost is negligible.

  4. INT8 inference reduces active time
       INT8 ops are ~2–4× faster than float on Cortex-M4 with DSP,
       cutting CPU-active time and therefore dynamic power.

  5. Compiler flags for code size
       Use -Os (optimize for size) in Arduino build flags.
       Reduces Flash usage, leaving room for OTA updates.
""")


# ══════════════════════════════════════════════════════════════════════
#  SUMMARY REPORT
# ══════════════════════════════════════════════════════════════════════

def print_summary(quant_stats, latency_stats, power_stats, accuracy_int8, accuracy_f32):
    print("\n" + "="*70)
    print("  OPTIMIZATION SUMMARY REPORT")
    print("  Target: Arduino Nano 33 BLE Sense (nRF52840)")
    print("="*70)

    print(f"""
  A. Model Quantization
     ┌─────────────────┬──────────┬──────────────────────────────┐
     │ Format          │ Size     │ Note                         │
     ├─────────────────┼──────────┼──────────────────────────────┤
     │ Float32 (orig)  │ {quant_stats['float32_kb']:6.1f} KB │ Reference                    │
     │ Dynamic INT8    │ {quant_stats['dynamic_kb']:6.1f} KB │ Weights quantized            │
     │ Full INT8       │ {quant_stats['int8_kb']:6.1f} KB │ Weights + activations INT8   │
     └─────────────────┴──────────┴──────────────────────────────┘
     Compression ratio : {quant_stats['compression_ratio']:.1f}×
     Accuracy (Float32): {accuracy_f32:.2%}
     Accuracy (INT8)   : {accuracy_int8:.2%}  (Δ = {abs(accuracy_int8-accuracy_f32)*100:.2f}pp)

  B. Code Size Minimization
     • Model stored as C uint8_t array in Flash ({quant_stats['int8_kb']:.1f} KB / 1024 KB Flash)
     • Compile with -Os flag (size-optimized)
     • TFLite Micro runtime: ~25 KB Flash, ~15 KB RAM
     • Total estimated Flash usage: ~{quant_stats['int8_kb']+25:.0f} KB

  C. Real-time Inference
     • Host latency     : {latency_stats['mean_ms']:.2f} ms ± {latency_stats['std_ms']:.2f} ms
     • MCU estimate     : ~{latency_stats['mcu_est_ms']:.0f} ms
     • Stride period    : {STRIDE/SAMPLE_RATE_HZ*1000:.0f} ms
     • Throughput       : {latency_stats['throughput']:.1f} inferences/sec (host)
     • Real-time OK?    : {'✅ Yes' if latency_stats['mcu_est_ms'] < STRIDE/SAMPLE_RATE_HZ*1000 else '⚠️  Increase STRIDE'}

  D. Power Efficiency
     • CPU duty cycle   : {power_stats['duty_pct']:.1f}%
     • Total current    : {power_stats['i_total_mA']:.3f} mA
     • Power            : {power_stats['power_mW']:.2f} mW
     • Battery life     : ~{power_stats['life_600mAh_h']/24:.0f} days (600 mAh LiPo)
""")
    print("="*70)


# ══════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════

def main():
    print("="*70)
    print("  TinyML Fall Detection — Optimization Pipeline")
    print("="*70)

    # ── Load model & encoder ─────────────────────────────────────────
    print("\n[1] Loading trained model…")
    model = keras.models.load_model(MODEL_PATH)
    label_encoder = joblib.load(LABEL_ENC_PATH)
    num_classes = len(label_encoder.classes_)
    print(f"    Classes: {list(label_encoder.classes_)}")

    # ── Load a small test/calibration set ────────────────────────────
    # Replace this block with your actual data loader if available.
    # We generate synthetic data here so the script is self-contained.
    print("\n[2] Preparing calibration & test data…")
    try:
        from load_data import load_and_augment_data   # your existing loader
        X_all, y_all = load_and_augment_data(DATA_DIR, WINDOW_SIZE, 50)
        from sklearn.preprocessing import LabelEncoder as LE
        ye = LE().fit_transform(y_all)
        from sklearn.model_selection import train_test_split
        _, X_test, _, y_test = train_test_split(X_all, ye, test_size=0.15,
                                                random_state=42, stratify=ye)
        X_cal = X_all[:300]
        print(f"    Calibration: {len(X_cal)} windows | Test: {len(X_test)} windows")
    except Exception:
        print("    (Using synthetic data — replace with your real data loader)")
        N = 500
        X_test  = np.random.randn(N, WINDOW_SIZE, NUM_CHANNELS).astype(np.float32)
        y_test  = np.random.randint(0, num_classes, N)
        X_cal   = X_test[:300]

    y_test_cat = keras.utils.to_categorical(y_test, num_classes)

    # Float32 baseline accuracy
    _, acc_f32 = model.evaluate(X_test, y_test_cat, verbose=0)
    print(f"    Float32 baseline accuracy: {acc_f32:.4f}")

    # ── A. Quantization ──────────────────────────────────────────────
    print("\n[A] Quantizing model…")
    tflite_dynamic, tflite_int8, quant_stats = quantize_model(model, X_cal)

    # ── B. C Header ──────────────────────────────────────────────────
    print("\n[B] Generating C header for Arduino…")
    tflite_to_c_header(tflite_int8)

    # Optional pruning (requires tensorflow-model-optimization)
    try:
        import tensorflow_model_optimization as tfmot
        print("\n[B2] Applying magnitude pruning…")
        from sklearn.model_selection import train_test_split
        X_tr, X_v, y_tr, y_v = train_test_split(X_cal,
            keras.utils.to_categorical(y_test[:len(X_cal)], num_classes),
            test_size=0.2, random_state=42)
        pruned_model, sparsity = apply_pruning(model, X_tr, y_tr, X_v, y_v,
                                               target_sparsity=0.50, epochs=5)
        print(f"    Pruning complete — sparsity: {sparsity:.1%}")
    except ImportError:
        print("\n[B2] Skipping pruning (install: pip install tensorflow-model-optimization)")

    # ── C. Latency Benchmark ─────────────────────────────────────────
    print("\n[C] Benchmarking INT8 inference latency…")
    preds, latency_stats = benchmark_tflite(tflite_int8, X_test,
                                            label_encoder, n_runs=200,
                                            use_int8=True)
    acc_int8 = accuracy_score(y_test[:len(preds)], preds)
    print(f"\n    INT8 accuracy: {acc_int8:.4f}")

    # ── D. Power Estimation ──────────────────────────────────────────
    print("\n[D] Estimating power consumption…")
    stride_ms  = STRIDE / SAMPLE_RATE_HZ * 1000
    power_stats = estimate_power(
        inference_time_ms = latency_stats["mcu_est_ms"],
        stride_ms         = stride_ms,
        alert_rate_per_hour = 1.0,
    )
    print_power_optimization_tips()

    # ── Summary ──────────────────────────────────────────────────────
    print_summary(quant_stats, latency_stats, power_stats, acc_int8, acc_f32)

    print("\nOutput files:")
    print(f"  {TFLITE_FLOAT_PATH}  — Float32 TFLite model")
    print(f"  {TFLITE_INT8_PATH}   — INT8 quantized TFLite model  ← deploy this")
    print(f"  {HEADER_PATH}        — C header for TFLite Micro / Arduino")


if __name__ == "__main__":
    main()
