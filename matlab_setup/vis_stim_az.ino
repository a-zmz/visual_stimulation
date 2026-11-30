int ch_led = 9;
int ch_led_IR = 17;
int ch_synch = 14;
long timer1=millis();

void setup() {
  pinMode(ch_led, OUTPUT);
  pinMode(ch_synch, OUTPUT);
  pinMode(ch_led_IR, OUTPUT);
  digitalWrite(ch_synch, LOW);
  digitalWrite(ch_led, LOW); //high means LED is off
  digitalWrite(ch_led_IR, LOW); //high means IR LED is off
     
  // put your setup code here, to run once:
  Serial.begin(115200);
  
}

void loop() {
  // put your main code here, to run repeatedly:
  delay(1);
  if (millis()-timer1>=50) // led lights up for 50ms, so does TTL pulse
  {
    digitalWrite(ch_synch, LOW);
    digitalWrite(ch_led, LOW); //high means LED is off
  }
}

 void serialEvent()
  {
    while (Serial.available()) {
      int inChar = (char)Serial.read();
      if (inChar == '1')  //synch pulse start
      {
        digitalWrite(ch_synch, HIGH);
        digitalWrite(ch_led, HIGH); //low means LED is ON
        timer1=millis();
      }
      if (inChar == '2')
      
      {
        digitalWrite(ch_led_IR, HIGH); //high means IR LED is on
        //timer1=millis();
      }
      if (inChar == '3')
      {
        digitalWrite(ch_led_IR, LOW); //low means IR LED is off
        //timer1=millis();
      }
    }
  }
