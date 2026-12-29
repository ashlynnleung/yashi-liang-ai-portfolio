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

// ============================================================================
// TFLite Micro Configuration
// ============================================================================
constexpr int kTensorArenaSize = 80 * 1024;
uint8_t tensor_arena[kTensorArenaSize];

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
    32
);


// ============================================================================
// IMU Configuration
// ============================================================================
#define WINDOW_SIZE     100
#define STRIDE          50
#define NUM_CHANNELS    6
#define SAMPLE_RATE_HZ  100

const float global_mean[NUM_CHANNELS] = {
    -0.03439918f, -0.06184999f, -0.04786372f, 
    -0.01645624f, 0.00141943f, 0.00324330f
};

const float global_std[NUM_CHANNELS] = {
    0.98225266f, 0.96905309f, 0.97276264f, 
    1.03619134f, 1.03371179f, 1.04016113f
};

const int NUM_CLASSES = 11;

#define VOTE_WINDOW 8

float smooth_conf = 0.0f;
#define ALPHA 0.3f

bool fall_state = false;
#define TH_HIGH 0.80f
#define TH_LOW  0.70f

float vote_buffer[VOTE_WINDOW][NUM_CLASSES];
int vote_idx = 0;
bool vote_filled = false;

float imu_buffer[WINDOW_SIZE][NUM_CHANNELS];
int buffer_write_idx = 0;
bool buffer_full = false;
bool alarm_triggered = false;
bool ble_ok = false;

#define FALL_THRESHOLD_COUNT  3
int fall_detection_counter = 0;
unsigned long last_inference_time = 0;
unsigned long inference_interval_ms = (STRIDE * 1000) / SAMPLE_RATE_HZ;
float last_confidence = 0.0f;

#define LED_RED       22
#define LED_GREEN     23
#define LED_BLUE      24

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

void readIMUAndUpdateBuffer() {
    if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
        float ax, ay, az, gx, gy, gz;
        IMU.readAcceleration(ax, ay, az);
        IMU.readGyroscope(gx, gy, gz);

        Serial.print(ax, 3);
        Serial.print("\t");

        Serial.print(ay, 3);
        Serial.print("\t");

        Serial.print(az, 3);
        Serial.print("\t");

        Serial.print(gx, 3);
        Serial.print("\t");

        Serial.print(gy, 3);
        Serial.print("\t");

        Serial.println(gz, 3);
        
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
    
    int start_idx = buffer_write_idx;
    
    float input_scale = model_input->params.scale;
    int input_zp = model_input->params.zero_point;
    int8_t* input_data = model_input->data.int8;
    

    for (int i = 0; i < WINDOW_SIZE; i++) {
        int idx = (start_idx + i) % WINDOW_SIZE;

        for (int ch = 0; ch < NUM_CHANNELS; ch++) {

            float normalized = (imu_buffer[idx][ch] - global_mean[ch]) / global_std[ch];
            int quantized = (int)(normalized / input_scale + input_zp);

            if (quantized > 127) quantized = 127;
            if (quantized < -128) quantized = -128;

            // Conv2D (100,1,6) flatten index,Shape = [1, 100, 1, 6]
            int flat_index = (i * 1 * NUM_CHANNELS) + (0 * NUM_CHANNELS) + ch;

            input_data[flat_index] = (int8_t)quantized;
        }
    }
    
    if (interpreter->Invoke() != kTfLiteOk) return -1;
    
    float output_scale = model_output->params.scale;
    int output_zp = model_output->params.zero_point;
    int8_t* output_data = model_output->data.int8;
    
    float max_prob = -1;
    int pred_class = -1;


    // 1. dequantize + store into vote buffer
    for (int i = 0; i < NUM_CLASSES; i++) {
        float prob = (output_data[i] - output_zp) * output_scale;
        vote_buffer[vote_idx][i] = prob;
    }

    // 2. update index
    vote_idx++;
    if (vote_idx >= VOTE_WINDOW) {
        vote_idx = 0;
        vote_filled = true;
    }

    // 3. if not enough history, fallback to current frame
    if (!vote_filled) {
        for (int i = 0; i < NUM_CLASSES; i++) {
            float prob = vote_buffer[(vote_idx - 1 + VOTE_WINDOW) % VOTE_WINDOW][i];
            if (prob > max_prob) {
                max_prob = prob;
                pred_class = i;
            }
        }
        last_confidence = max_prob;
        return pred_class;
    }

    // 4. soft voting (average probabilities)
    float avg[NUM_CLASSES] = {0};

    int valid_frames = vote_filled ? VOTE_WINDOW : vote_idx;

    for (int c = 0; c < NUM_CLASSES; c++) {
        for (int t = 0; t < valid_frames; t++) {

            int idx = (vote_idx + VOTE_WINDOW - 1 - t) % VOTE_WINDOW;

            avg[c] += vote_buffer[idx][c];
        }
        avg[c] /= valid_frames;
    }

    // 5. argmax on averaged probs
    for (int i = 0; i < NUM_CLASSES; i++) {
        if (avg[i] > max_prob) {
            max_prob = avg[i];
            pred_class = i;
        }
    }
    float new_conf = max_prob;
    smooth_conf = ALPHA * new_conf + (1 - ALPHA) * smooth_conf;
    last_confidence = max_prob;
    return pred_class;

}

// ============================================================================
// Setup
// ============================================================================
void setup() {
    Serial.begin(115200);
    delay(2000);
    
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
    
    for (int i = 0; i < VOTE_WINDOW; i++) {
        for (int j = 0; j < NUM_CLASSES; j++) {
            vote_buffer[i][j] = 0.0f;
        }
    }

    static tflite::MicroErrorReporter micro_error_reporter;
    error_reporter = &micro_error_reporter;
    
    model = tflite::GetModel(fall_detect_model);
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        error_reporter->Report("Model version mismatch");
        while (1);
    }
    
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
    
    static tflite::MicroInterpreter static_interpreter(
        model, micro_resolver, tensor_arena, kTensorArenaSize, error_reporter);
    interpreter = &static_interpreter;
    
    if (interpreter->AllocateTensors() != kTfLiteOk) {
        error_reporter->Report("AllocateTensors failed");
        while (1);
    }
    
    model_input = interpreter->input(0);
    Serial.println("Input tensor shape:");
    for (int i = 0; i < model_input->dims->size; i++) {
        Serial.println(model_input->dims->data[i]);
    }

    model_output = interpreter->output(0);
    
    Serial.println("System Ready!");

    // BLE
    ble_ok = BLE.begin();

    if (!ble_ok) {
        Serial.println("BLE failed! Continue without BLE.");
    } else {
        BLE.setLocalName("FallDetector");
        BLE.setAdvertisedService(fallService);
        fallService.addCharacteristic(fallCharacteristic);
        BLE.addService(fallService);
        fallCharacteristic.writeValue("System Ready");
        BLE.advertise();
        Serial.println("BLE advertising...");
    }
}

// ============================================================================
// Loop
// ============================================================================
void loop() {
    if (ble_ok) {
        BLE.poll();
    }

    if (alarm_triggered) {
        if (ble_ok) {BLE.poll();
            static unsigned long last_notify = 0;
            if (millis() - last_notify > 1000) {
                last_notify = millis();
                fallCharacteristic.writeValue("FALL DETECTED");
            }
        }
        // Keep BLE alive
        delay(10);
        return;
    }
    unsigned long current_time = millis();
    
    readIMUAndUpdateBuffer();
    
    if (current_time - last_inference_time >= inference_interval_ms) {
        last_inference_time = current_time;
        
        int prediction = runInference();
        
        if (prediction >= 0) {
            Serial.print("Prediction: ");
            Serial.print(class_labels[prediction]);
            Serial.print(" | confidence: ");
            Serial.println(last_confidence, 3);


            bool is_fall = isFallClass(prediction);

            // ===== Step 3: hysteresis state machine =====
            if (!fall_state) {

                // 进入 fall 状态（高阈值）
                if (is_fall && smooth_conf > TH_HIGH) {
                    fall_state = true;
                    fall_detection_counter++;

                    Serial.print("Fall counter: ");
                    Serial.print(fall_detection_counter);
                    Serial.print("/");
                    Serial.println(FALL_THRESHOLD_COUNT);
                }

            } else {

                // 已经在 fall 状态（低阈值维持）
                if (is_fall && smooth_conf > TH_LOW) {

                    fall_detection_counter++;

                    Serial.print("Fall counter: ");
                    Serial.print(fall_detection_counter);
                    Serial.print("/");
                    Serial.println(FALL_THRESHOLD_COUNT);

                } else {

                    // 退出 fall 状态
                    fall_state = false;
                    fall_detection_counter = 0;
                }
            }

            // ===== final trigger =====
            if (fall_detection_counter >= FALL_THRESHOLD_COUNT) {
                alarm_triggered = true;

                if (ble_ok) {
                    fallCharacteristic.writeValue("FALL DETECTED");
                }

                sendAlert(prediction);
                indicateFallDetected();
            } 
            else {
                if (!fall_state) {
                    indicateNormal();
                } else {
                    indicateWarning();
                }
            }   

        }
        
        digitalWrite(LED_BUILTIN, HIGH);
        delay(15);
        digitalWrite(LED_BUILTIN, LOW);
    }
}
