#include <Arduino.h>
#include "TensorFlowLite.h"
#include "tensorflow/lite/micro/kernels/micro_ops.h"
#include "tensorflow/lite/micro/micro_error_reporter.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/version.h"
#include "fall_detect_model.h"
#include <Arduino_LSM9DS1.h>

// ============================================================================
// TFLite Micro Configuration
// ============================================================================
constexpr int kTensorArenaSize = 60 * 1024;
uint8_t tensor_arena[kTensorArenaSize];

namespace {
    tflite::ErrorReporter* error_reporter = nullptr;
    const tflite::Model* model = nullptr;
    tflite::MicroInterpreter* interpreter = nullptr;
    TfLiteTensor* model_input = nullptr;
    TfLiteTensor* model_output = nullptr;
}

// ============================================================================
// IMU Configuration
// ============================================================================
#define WINDOW_SIZE     100
#define STRIDE          50
#define NUM_CHANNELS    6
#define SAMPLE_RATE_HZ  100

float imu_buffer[WINDOW_SIZE][NUM_CHANNELS];
int buffer_write_idx = 0;
bool buffer_full = false;

#define FALL_THRESHOLD_COUNT  3
int fall_detection_counter = 0;
unsigned long last_inference_time = 0;
unsigned long inference_interval_ms = (STRIDE * 1000) / SAMPLE_RATE_HZ;

#define LED_RED       22
#define LED_GREEN     23
#define LED_BLUE      24

// Update these from your training data
const float mean[NUM_CHANNELS] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f};
const float std_vals[NUM_CHANNELS] = {1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f};

const char* class_labels[] = {
    "fall_backward", "fall_forward", "fall_left", "fall_right",
    "sitting_down", "standing_up", "walking", "sitting",
    "standing", "fall_down", "unknown"
};
const int NUM_CLASSES = 11;

// ============================================================================
// Helper Functions
// ============================================================================
void setLEDColor(int r, int g, int b) {
    analogWrite(LED_RED, r);
    analogWrite(LED_GREEN, g);
    analogWrite(LED_BLUE, b);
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
    setLEDColor(0, 0, 255);
}

void readIMUAndUpdateBuffer() {
    if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
        float ax, ay, az, gx, gy, gz;
        IMU.readAcceleration(ax, ay, az);
        IMU.readGyroscope(gx, gy, gz);
        
        imu_buffer[buffer_write_idx][0] = ax;
        imu_buffer[buffer_write_idx][1] = ay;
        imu_buffer[buffer_write_idx][2] = az;
        imu_buffer[buffer_write_idx][3] = gx;
        imu_buffer[buffer_write_idx][4] = gy;
        imu_buffer[buffer_write_idx][5] = gz;
        
        buffer_write_idx++;
        if (buffer_write_idx >= WINDOW_SIZE) {
            buffer_write_idx = 0;
            buffer_full = true;
        }
    }
}

bool isFallClass(int class_id) {
    if (class_id < 0) return false;
    const char* label = class_labels[class_id];
    for (int i = 0; label[i] != '\0'; i++) {
        if (label[i] == 'f' && label[i+1] == 'a' && label[i+2] == 'l' && label[i+3] == 'l') {
            return true;
        }
    }
    return false;
}

void sendAlert(int class_id) {
    Serial.println("");
    Serial.println("========================================");
    Serial.print("⚠️ FALL DETECTED! Activity: ");
    Serial.println(class_labels[class_id]);
    Serial.println("========================================");
}

int runInference() {
    if (!buffer_full) return -1;
    
    int start_idx = (buffer_write_idx >= STRIDE) ? buffer_write_idx - STRIDE : WINDOW_SIZE - (STRIDE - buffer_write_idx);
    
    float input_scale = model_input->params.scale;
    int input_zp = model_input->params.zero_point;
    int8_t* input_data = model_input->data.int8;
    
    for (int i = 0; i < WINDOW_SIZE; i++) {
        int idx = (start_idx + i) % WINDOW_SIZE;
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            float normalized = (imu_buffer[idx][ch] - mean[ch]) / std_vals[ch];
            int quantized = (int)(normalized / input_scale + input_zp);
            if (quantized > 127) quantized = 127;
            if (quantized < -128) quantized = -128;
            input_data[i * NUM_CHANNELS + ch] = (int8_t)quantized;
        }
    }
    
    if (interpreter->Invoke() != kTfLiteOk) return -1;
    
    float output_scale = model_output->params.scale;
    int output_zp = model_output->params.zero_point;
    int8_t* output_data = model_output->data.int8;
    
    float max_prob = -1;
    int pred_class = -1;
    for (int i = 0; i < NUM_CLASSES; i++) {
        float prob = (output_data[i] - output_zp) * output_scale;
        if (prob > max_prob) {
            max_prob = prob;
            pred_class = i;
        }
    }
    return pred_class;
}

// ============================================================================
// Setup
// ============================================================================
void setup() {
    Serial.begin(115200);
    while (!Serial);
    
    Serial.println("Fall Detection Starting...");
    
    if (!IMU.begin()) {
        Serial.println("IMU failed!");
        while (1);
    }
    
    pinMode(LED_BUILTIN, OUTPUT);
    pinMode(LED_RED, OUTPUT);
    pinMode(LED_GREEN, OUTPUT);
    pinMode(LED_BLUE, OUTPUT);
    setLEDColor(0, 255, 0);
    
    static tflite::MicroErrorReporter micro_error_reporter;
    error_reporter = &micro_error_reporter;
    
    model = tflite::GetModel(fall_detect_model);
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        error_reporter->Report("Model version mismatch");
        while (1);
    }
    
    static tflite::MicroMutableOpResolver<3> micro_resolver(error_reporter);
    micro_resolver.AddFullyConnected();
    micro_resolver.AddQuantize();
    micro_resolver.AddDequantize();
    
    static tflite::MicroInterpreter static_interpreter(
        model, micro_resolver, tensor_arena, kTensorArenaSize, error_reporter);
    interpreter = &static_interpreter;
    
    if (interpreter->AllocateTensors() != kTfLiteOk) {
        error_reporter->Report("AllocateTensors failed");
        while (1);
    }
    
    model_input = interpreter->input(0);
    model_output = interpreter->output(0);
    
    Serial.println("System Ready!");
}

// ============================================================================
// Loop
// ============================================================================
void loop() {
    unsigned long current_time = millis();
    
    readIMUAndUpdateBuffer();
    
    if (current_time - last_inference_time >= inference_interval_ms) {
        last_inference_time = current_time;
        
        int prediction = runInference();
        
        if (prediction >= 0) {
            if (isFallClass(prediction)) {
                fall_detection_counter++;
                Serial.print("Fall counter: ");
                Serial.print(fall_detection_counter);
                Serial.print("/");
                Serial.println(FALL_THRESHOLD_COUNT);
                
                if (fall_detection_counter >= FALL_THRESHOLD_COUNT) {
                    sendAlert(prediction);
                    indicateFallDetected();
                    delay(10000);
                    fall_detection_counter = 0;
                    indicateNormal();
                } else {
                    indicateWarning();
                }
            } else {
                if (fall_detection_counter > 0) {
                    fall_detection_counter = 0;
                }
                indicateNormal();
            }
        }
        
        digitalWrite(LED_BUILTIN, HIGH);
        delay(15);
        digitalWrite(LED_BUILTIN, LOW);
    }
}