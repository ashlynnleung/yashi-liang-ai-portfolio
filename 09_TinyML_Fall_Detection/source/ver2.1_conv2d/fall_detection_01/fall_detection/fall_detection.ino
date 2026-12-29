#include <Arduino.h>
#include "TensorFlowLite.h"
#include "tensorflow/lite/micro/kernels/micro_ops.h"
#include "tensorflow/lite/micro/micro_error_reporter.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/version.h"
#include "fall_detect_model.h"
#include <Arduino_LSM9DS1.h>
#include <ArduinoBLE.h>
#include <math.h>

// ============================================================================
// TFLite Micro Configuration
// ============================================================================
constexpr int kTensorArenaSize = 80 * 1024;
uint8_t tensor_arena[kTensorArenaSize] __attribute__((aligned(16)));

namespace {
    tflite::ErrorReporter* error_reporter = nullptr;
    const tflite::Model* model = nullptr;
    tflite::MicroInterpreter* interpreter = nullptr;
    TfLiteTensor* model_input = nullptr;
    TfLiteTensor* model_output = nullptr;
}

// ============================================================================
// BLE Configuration
// ============================================================================
BLEService fallService("19B10000-E8F2-537E-4F6C-D104768A1214");
BLEStringCharacteristic fallCharacteristic(
    "19B10001-E8F2-537E-4F6C-D104768A1214",
    BLERead | BLENotify,
    64
);

// ============================================================================
// IMU Configuration
// ============================================================================
#define WINDOW_SIZE     100
#define STRIDE          50
#define NUM_CHANNELS    6
#define SAMPLE_RATE_HZ  100

const int NUM_CLASSES = 11;

// EMA normalization parameters
#define EMA_ALPHA           0.98f   // Smoothing factor (higher = slower adaptation)
#define MIN_STD             0.01f   // Minimum standard deviation to avoid division by zero

// Fall detection thresholds
#define TH_HIGH             0.85f
#define TH_LOW              0.70f
#define MIN_CONF_DIFF       0.20f

// Stability requirements
#define STABLE_THRESHOLD    3
#define FALL_THRESHOLD_COUNT  3

// Voting and smoothing
#define VOTE_WINDOW         5
#define ALPHA               0.4f

// Anti-false-alarm parameters
#define HISTORY_SIZE        10
#define FALSE_ALARM_WINDOW_MS 5000
#define MAX_WALKING_CONF    0.70f

// Buffers
float imu_buffer[WINDOW_SIZE][NUM_CHANNELS];
int buffer_write_idx = 0;
bool buffer_ready = false;

// EMA state
float ema_mean[NUM_CHANNELS] = {0};
float ema_var[NUM_CHANNELS] = {0};
float ema_std[NUM_CHANNELS] = {0};
bool ema_initialized = false;

float vote_buffer[VOTE_WINDOW][NUM_CLASSES];
int vote_idx = 0;
bool vote_filled = false;

// Detection state
bool alarm_triggered = false;
bool ble_ok = false;
int fall_detection_counter = 0;
unsigned long last_inference_time = 0;
unsigned long inference_interval_ms = (STRIDE * 1000) / SAMPLE_RATE_HZ;
float last_confidence = 0.0f;
float second_confidence = 0.0f;
float smooth_conf = 0.0f;
bool fall_state = false;

// Stability tracking
int last_prediction = -1;
int same_prediction_count = 0;

// Anti-false-alarm tracking
int recent_predictions[HISTORY_SIZE];
int recent_idx = 0;
int last_stable_non_fall = -1;
float last_stable_non_fall_conf = 0.0f;
unsigned long last_stable_non_fall_time = 0;
int history_fall_count = 0;
int history_total_count = 0;

// LED pins
#define LED_RED       22
#define LED_GREEN     23
#define LED_BLUE      24

// Class labels
const char* class_labels[] = {
    "bending",
    "fall_backward",
    "fall_forward",
    "fall_left",
    "fall_right",
    "sitting_down",
    "sitting_still",
    "squatting",
    "standing_still",
    "standing_up",
    "walking"
};

const int FALL_CLASS_IDS[] = {1, 2, 3, 4};
const int NUM_FALL_CLASSES = 4;

// ============================================================================
// Helper Functions
// ============================================================================
void setLEDColor(int r, int g, int b) {
    analogWrite(LED_RED, 255 - r);
    analogWrite(LED_GREEN, 255 - g);
    analogWrite(LED_BLUE, 255 - b);
}

void indicateNormal() { setLEDColor(0, 255, 0); }
void indicateWarning() { setLEDColor(255, 255, 0); }
void indicateFallDetected() {
    for (int i = 0; i < 3; i++) {
        setLEDColor(255, 0, 0);
        delay(100);
        setLEDColor(0, 0, 0);
        delay(100);
    }
    setLEDColor(255, 0, 0);
}

bool isFallClass(int class_id) {
    if (class_id < 0) return false;
    for (int i = 0; i < NUM_FALL_CLASSES; i++) {
        if (class_id == FALL_CLASS_IDS[i]) return true;
    }
    return false;
}

bool isStableNonFallClass(int class_id) {
    if (class_id < 0) return false;
    const char* label = class_labels[class_id];
    return (strstr(label, "walking") != nullptr ||
            strstr(label, "sitting") != nullptr ||
            strstr(label, "standing") != nullptr);
}

void sendAlert(int class_id) {
    Serial.println("");
    Serial.println("========================================");
    Serial.print("⚠️ FALL DETECTED! Activity: ");
    Serial.println(class_labels[class_id]);
    Serial.print("Confidence: ");
    Serial.println(last_confidence, 3);
    Serial.println("========================================");
    
    if (ble_ok) {
        char alertMsg[64];
        snprintf(alertMsg, 64, "FALL:%s:%.2f", class_labels[class_id], last_confidence);
        fallCharacteristic.writeValue(alertMsg);
    }
}

// ============================================================================
// EMA Normalization Functions
// ============================================================================
void updateEMANormalization(float sample[NUM_CHANNELS]) {
    if (!ema_initialized) {
        // First sample: initialize EMA
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            ema_mean[ch] = sample[ch];
            ema_var[ch] = MIN_STD * MIN_STD;
            ema_std[ch] = MIN_STD;
        }
        ema_initialized = true;
    } else {
        // Update EMA for each channel
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            // Update mean
            float diff = sample[ch] - ema_mean[ch];
            ema_mean[ch] = EMA_ALPHA * ema_mean[ch] + (1 - EMA_ALPHA) * sample[ch];
            
            // Update variance using Welford's online algorithm
            float new_diff = sample[ch] - ema_mean[ch];
            ema_var[ch] = EMA_ALPHA * ema_var[ch] + (1 - EMA_ALPHA) * diff * new_diff;
            
            // Ensure minimum variance
            if (ema_var[ch] < MIN_STD * MIN_STD) {
                ema_var[ch] = MIN_STD * MIN_STD;
            }
            ema_std[ch] = sqrt(ema_var[ch]);
        }
    }
}

float normalizeSample(float value, int channel) {
    // Apply EMA normalization (same as training's per-file normalization)
    return (value - ema_mean[channel]) / ema_std[channel];
}

void resetEMANormalization() {
    ema_initialized = false;
    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        ema_mean[ch] = 0;
        ema_var[ch] = 0;
        ema_std[ch] = MIN_STD;
    }
}

// ============================================================================
// IMU Data Collection
// ============================================================================
void readIMUAndUpdateBuffer() {
    if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
        float ax, ay, az, gx, gy, gz;
        IMU.readAcceleration(ax, ay, az);
        IMU.readGyroscope(gx, gy, gz);
        
        float sample[NUM_CHANNELS] = {ax, ay, az, gx, gy, gz};
        
        // Update EMA normalization with raw data
        updateEMANormalization(sample);
        
        // Store in buffer (store raw data, normalization happens during inference)
        imu_buffer[buffer_write_idx][0] = ax;
        imu_buffer[buffer_write_idx][1] = ay;
        imu_buffer[buffer_write_idx][2] = az;
        imu_buffer[buffer_write_idx][3] = gx;
        imu_buffer[buffer_write_idx][4] = gy;
        imu_buffer[buffer_write_idx][5] = gz;
        
        buffer_write_idx++;
        if (buffer_write_idx >= WINDOW_SIZE) {
            buffer_write_idx = 0;
            buffer_ready = true;
        }
    }
}

void getTop2Probabilities(float probs[NUM_CLASSES], int& top1_idx, int& top2_idx, float& top1_val, float& top2_val) {
    top1_idx = -1;
    top2_idx = -1;
    top1_val = -1.0f;
    top2_val = -1.0f;
    
    for (int i = 0; i < NUM_CLASSES; i++) {
        if (probs[i] > top1_val) {
            top2_val = top1_val;
            top2_idx = top1_idx;
            top1_val = probs[i];
            top1_idx = i;
        } else if (probs[i] > top2_val) {
            top2_val = probs[i];
            top2_idx = i;
        }
    }
}

// ============================================================================
// Inference
// ============================================================================
int runInference() {
    if (!buffer_ready || !ema_initialized) return -1;
    
    float input_scale = model_input->params.scale;
    int input_zp = model_input->params.zero_point;
    int8_t* input_data = model_input->data.int8;
    
    // Apply EMA normalization to entire window
    for (int i = 0; i < WINDOW_SIZE; i++) {
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            // Normalize using current EMA statistics
            float normalized = normalizeSample(imu_buffer[i][ch], ch);
            
            // Quantize to int8
            int quantized = (int)(normalized / input_scale + input_zp);
            if (quantized > 127) quantized = 127;
            if (quantized < -128) quantized = -128;
            
            input_data[i * NUM_CHANNELS + ch] = (int8_t)quantized;
        }
    }
    
    // Run inference
    if (interpreter->Invoke() != kTfLiteOk) return -1;
    
    float output_scale = model_output->params.scale;
    int output_zp = model_output->params.zero_point;
    int8_t* output_data = model_output->data.int8;
    
    // Dequantize and store in vote buffer
    float current_probs[NUM_CLASSES];
    for (int i = 0; i < NUM_CLASSES; i++) {
        current_probs[i] = (output_data[i] - output_zp) * output_scale;
        vote_buffer[vote_idx][i] = current_probs[i];
    }
    
    // Get top 2 probabilities
    int top1_idx, top2_idx;
    float top1_val, top2_val;
    getTop2Probabilities(current_probs, top1_idx, top2_idx, top1_val, top2_val);
    last_confidence = top1_val;
    second_confidence = top2_val;
    
    // Update vote index
    vote_idx++;
    if (vote_idx >= VOTE_WINDOW) {
        vote_idx = 0;
        vote_filled = true;
    }
    
    // If not enough history, return current prediction
    if (!vote_filled) {
        return top1_idx;
    }
    
    // Soft voting: average probabilities over vote window
    float avg[NUM_CLASSES] = {0};
    for (int c = 0; c < NUM_CLASSES; c++) {
        for (int t = 0; t < VOTE_WINDOW; t++) {
            avg[c] += vote_buffer[t][c];
        }
        avg[c] /= VOTE_WINDOW;
    }
    
    // Find best from averaged probabilities
    float max_prob = -1;
    int pred_class = -1;
    for (int i = 0; i < NUM_CLASSES; i++) {
        if (avg[i] > max_prob) {
            max_prob = avg[i];
            pred_class = i;
        }
    }
    
    smooth_conf = ALPHA * max_prob + (1 - ALPHA) * smooth_conf;
    last_confidence = max_prob;
    
    return pred_class;
}

// ============================================================================
// Setup
// ============================================================================
void setup() {
    Serial.begin(115200);
    delay(2000);
    
    Serial.println("========================================");
    Serial.println("Fall Detection System - EMA Normalization");
    Serial.println("========================================");
    Serial.print("EMA alpha: ");
    Serial.println(EMA_ALPHA);
    Serial.print("EMA min std: ");
    Serial.println(MIN_STD);
    Serial.println("========================================");
    
    // Initialize IMU
    if (!IMU.begin()) {
        Serial.println("❌ IMU failed!");
        while (1);
    }
    Serial.println("✅ IMU initialized");
    
    // Initialize LEDs
    pinMode(LED_BUILTIN, OUTPUT);
    pinMode(LED_RED, OUTPUT);
    pinMode(LED_GREEN, OUTPUT);
    pinMode(LED_BLUE, OUTPUT);
    setLEDColor(0, 255, 0);
    
    // Initialize buffers
    for (int i = 0; i < VOTE_WINDOW; i++) {
        for (int j = 0; j < NUM_CLASSES; j++) {
            vote_buffer[i][j] = 0.0f;
        }
    }
    
    for (int i = 0; i < HISTORY_SIZE; i++) {
        recent_predictions[i] = -1;
    }
    
    // Load TFLite model
    static tflite::MicroErrorReporter micro_error_reporter;
    error_reporter = &micro_error_reporter;
    
    model = tflite::GetModel(fall_detect_model);
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        error_reporter->Report("Model version mismatch");
        while (1);
    }
    Serial.println("✅ Model loaded");
    
    // Setup operations resolver
    static tflite::MicroMutableOpResolver<12> micro_resolver(error_reporter);
    micro_resolver.AddConv2D();
    micro_resolver.AddDepthwiseConv2D();
    micro_resolver.AddFullyConnected();
    micro_resolver.AddReshape();
    micro_resolver.AddSoftmax();
    micro_resolver.AddQuantize();
    micro_resolver.AddDequantize();
    micro_resolver.AddMaxPool2D();
    micro_resolver.AddMean();
    micro_resolver.AddAveragePool2D();
    micro_resolver.AddMul();   
    micro_resolver.AddAdd();   
    
    // Create interpreter
    static tflite::MicroInterpreter static_interpreter(
        model, micro_resolver, tensor_arena, kTensorArenaSize, error_reporter);
    interpreter = &static_interpreter;
    
    // Allocate tensors
    if (interpreter->AllocateTensors() != kTfLiteOk) {
        error_reporter->Report("AllocateTensors failed");
        while (1);
    }
    Serial.println("✅ Tensors allocated");
    
    // Get input/output tensors
    model_input = interpreter->input(0);
    model_output = interpreter->output(0);
    
    Serial.println("✅ System Ready!");
    Serial.println("🟢 Green: Normal | 🟡 Yellow: Warning | 🔴 Red: FALL");
    Serial.println("");
    
    // Initialize BLE
    ble_ok = BLE.begin();
    if (!ble_ok) {
        Serial.println("⚠️ BLE failed! Continue without BLE.");
    } else {
        BLE.setLocalName("FallDetector");
        BLE.setAdvertisedService(fallService);
        fallService.addCharacteristic(fallCharacteristic);
        BLE.addService(fallService);
        fallCharacteristic.writeValue("Ready");
        BLE.advertise();
        Serial.println("✅ BLE advertising...");
    }
}

// ============================================================================
// Main Loop
// ============================================================================
void loop() {
    if (ble_ok) BLE.poll();
    
    if (alarm_triggered) {
        if (ble_ok) {
            static unsigned long last_notify = 0;
            if (millis() - last_notify > 2000) {
                last_notify = millis();
                fallCharacteristic.writeValue("FALL_DETECTED");
            }
        }
        delay(10);
        return;
    }
    
    unsigned long current_time = millis();
    readIMUAndUpdateBuffer();
    
    if (current_time - last_inference_time >= inference_interval_ms) {
        last_inference_time = current_time;
        
        int prediction = runInference();
        
        if (prediction >= 0) {
            Serial.print("→ ");
            Serial.print(class_labels[prediction]);
            Serial.print(" [");
            Serial.print(last_confidence, 2);
            if (second_confidence > 0) {
                Serial.print(" | diff:");
                Serial.print((last_confidence - second_confidence), 2);
            }
            Serial.print("]");
            
            // Print EMA stats occasionally for debugging
            if (millis() % 5000 < 100) {  // Every ~5 seconds
                Serial.print(" [EMA:");
                for (int ch = 0; ch < NUM_CHANNELS; ch++) {
                    Serial.print(ema_std[ch], 2);
                    if (ch < NUM_CHANNELS-1) Serial.print(",");
                }
                Serial.print("]");
            }
            
            bool is_fall = isFallClass(prediction);
            float conf_diff = last_confidence - second_confidence;
            bool confident_enough = (last_confidence > TH_HIGH) && (conf_diff > MIN_CONF_DIFF);
            
            // Update stability tracking
            if (prediction == last_prediction) {
                same_prediction_count++;
            } else {
                same_prediction_count = 1;
                last_prediction = prediction;
            }
            bool stable_enough = (same_prediction_count >= STABLE_THRESHOLD);
            
            // Update recent predictions history
            recent_predictions[recent_idx] = prediction;
            recent_idx = (recent_idx + 1) % HISTORY_SIZE;
            
            // Calculate recent non-fall ratio
            int recent_non_fall_count = 0;
            int recent_valid_count = 0;
            for (int i = 0; i < HISTORY_SIZE; i++) {
                if (recent_predictions[i] >= 0) {
                    recent_valid_count++;
                    if (!isFallClass(recent_predictions[i])) {
                        recent_non_fall_count++;
                    }
                }
            }
            float non_fall_ratio = (recent_valid_count > 0) ? 
                (float)recent_non_fall_count / recent_valid_count : 0;
            
            // Check for sudden switch
            bool is_sudden_switch = false;
            if (is_fall && confident_enough && non_fall_ratio > 0.6f && recent_valid_count >= HISTORY_SIZE/2) {
                is_sudden_switch = true;
                Serial.print(" ⚠️ SUDDEN");
            }
            
            // Check for false alarm
            bool is_potential_false_alarm = false;
            unsigned long time_since_last_stable = millis() - last_stable_non_fall_time;
            if (is_fall && last_stable_non_fall >= 0 && 
                last_stable_non_fall_conf > MAX_WALKING_CONF &&
                time_since_last_stable < FALSE_ALARM_WINDOW_MS) {
                is_potential_false_alarm = true;
                Serial.print(" 🚫 FALSE");
            }
            
            // Update stable non-fall tracking
            if (!is_fall && last_confidence > MAX_WALKING_CONF && isStableNonFallClass(prediction)) {
                last_stable_non_fall = prediction;
                last_stable_non_fall_conf = last_confidence;
                last_stable_non_fall_time = millis();
            }
            
            // Update running fall ratio
            history_total_count++;
            if (is_fall) {
                history_fall_count++;
            } else {
                history_fall_count = max(0, history_fall_count - 1);
            }
            float recent_fall_ratio = (history_total_count > 0) ? 
                (float)history_fall_count / history_total_count : 0;
            bool in_steady_non_fall = (history_total_count > 5) && (recent_fall_ratio < 0.3f);
            
            // Final decision
            bool valid_fall = is_fall && confident_enough && stable_enough && 
                              !is_sudden_switch && !is_potential_false_alarm && !in_steady_non_fall;
            
            if (valid_fall) {
                fall_detection_counter++;
                Serial.print(" ✓ FALL[");
                Serial.print(fall_detection_counter);
                Serial.print("/");
                Serial.print(FALL_THRESHOLD_COUNT);
                Serial.print("]");
                
                if (fall_detection_counter >= FALL_THRESHOLD_COUNT && !alarm_triggered) {
                    alarm_triggered = true;
                    sendAlert(prediction);
                    indicateFallDetected();
                } else if (fall_detection_counter > 0) {
                    indicateWarning();
                }
            } else {
                if (fall_detection_counter > 0) {
                    fall_detection_counter = 0;
                    Serial.print(" [RESET]");
                }
                if (!alarm_triggered) indicateNormal();
            }
            
            Serial.println();
        }
        
        digitalWrite(LED_BUILTIN, HIGH);
        delay(10);
        digitalWrite(LED_BUILTIN, LOW);
    }
}