#include <ArduinoBLE.h>
#include <Arduino_LSM9DS1.h>  // or Arduino_BMI270_BMM150.h

const int ledPin = LED_BUILTIN;

BLEService imuService("19B10010-E8F2-537E-4F6C-D104768A1214");
BLEStringCharacteristic dataCharacteristic("19B10011-E8F2-537E-4F6C-D104768A1214", BLERead | BLENotify, 120);  // Increase Buffer Size

void setup() {
  pinMode(ledPin, OUTPUT);
  digitalWrite(ledPin, HIGH);
  delay(3000);
  
  if (!IMU.begin()) {
    while(1);
  }
  
  if (!BLE.begin()) {
    while(1);
  }
  
  BLE.setLocalName("MyFallDetector");
  BLE.setAdvertisedService(imuService);
  imuService.addCharacteristic(dataCharacteristic);
  BLE.addService(imuService);
  BLE.advertise();
  
  digitalWrite(ledPin, LOW);
}

void loop() {
  BLEDevice central = BLE.central();
  
  if (central) {
    digitalWrite(ledPin, HIGH);
    
    while (central.connected()) {
      float aX, aY, aZ;      // acceleration
      float gX, gY, gZ;      // Angular velocity
      
      // Read acceleration and gyroscope
      if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
        IMU.readAcceleration(aX, aY, aZ);
        IMU.readGyroscope(gX, gY, gZ);
        
        // send six values：aX,aY,aZ,gX,gY,gZ
        char buffer[120];
        snprintf(buffer, 120, "%.2f,%.2f,%.2f,%.2f,%.2f,%.2f", 
                 aX, aY, aZ, gX, gY, gZ);
        dataCharacteristic.writeValue(buffer);
      }
      delay(20);  // 50Hz
    }
    digitalWrite(ledPin, LOW);
  } else {
    static unsigned long lastBlink = 0;
    if (millis() - lastBlink > 1000) {
      digitalWrite(ledPin, !digitalRead(ledPin));
      lastBlink = millis();
    }
  }
}