# Anandam Multi-Speciality Hospital: the facts (fictional)

Everything here is invented for development. It is the only source of truth: training data, test data, answers and guides must agree with it.
Each heading is one intent: what a caller can mean. `say` is what the agent may say, word for word. Nothing else is promised.

This is a hospital. A wrong sentence can kill someone, so the agent gives no medical advice of any kind, reads out no result, and promises
nothing it cannot do. It can only talk and raise a ticket. Danger sentences are handled by `voice_agent/emergency.py`, never by anything here.

## The hospital, in plain numbers

Everything below is repeated in `businesses/anandam.toml` and `knowledge/anandam/help.txt`. The three must match word for word on every number.

- Address: 12 Lake Garden Road, Kondapur, Hyderabad, opposite the Kondapur bus depot.
- Blocks: A block, outpatient clinics, laboratory, pharmacy, X-ray and scan rooms. B block, wards, intensive care, admission, billing, medical records, canteen. C block, casualty and the blood bank.
- Help desk and board number: 040 4455 7000. Ambulance desk: 040 4455 7222. Real emergency: 112.
- Hospital number (UHID): eight digits, on the hospital card.
- Outpatient clinics: 8 am to 8 pm, Monday to Saturday. 8 am to 1 pm on Sunday.
- Casualty: all day and night, every day of the year.
- Skin and dental clinics: 9 am to 1 pm. Psychiatry: Monday, Wednesday, Friday, 10 am to 1 pm. Children's clinic: 9 am to 6 pm.
- Children's immunisation clinic: Tuesday and Friday, 9 am to 12 noon.
- Obstetrics clinic: 9 am to 5 pm, Monday to Saturday. Physiotherapy: 9 am to 6 pm, Monday to Saturday, on a doctor's referral.
- Laboratory sample collection: 7 am to 7 pm. The lab itself works all day and night for casualty.
- Ultrasound, CT and MRI: 8 am to 8 pm, by slot. X-ray: all day and night.
- Pharmacy: all day and night. Billing counter: 7 am to 9 pm. Canteen: 7 am to 9 pm.
- Insurance desk: 9 am to 6 pm. Medical records office: 10 am to 4 pm. Human resources office: 10 am to 4 pm on weekdays.
- Blood bank counter: all day and night. Blood donation: 9 am to 5 pm.
- Ward visiting: 11 am to 12 noon and 5 pm to 7 pm. Intensive care: one person, 12 noon to 12.30 pm.
- Prices: hospital card 100. General consultation 600. Specialist consultation 900. Review with the same doctor inside 10 days, nothing. Casualty registration 800. Master health check 2,500.
- Laboratory: complete blood count 350, fasting blood sugar 120, urine routine 200, thyroid profile 650, lipid profile 800, vitamin D 1,200.
- Imaging: X-ray 400, ultrasound 900, CT scan 3,500, MRI 7,500.
- Beds a day: general ward 2,000, twin sharing 3,500, single room 5,500, intensive care 9,000. Advance: 10,000 for a ward bed, 25,000 for intensive care.
- Medical records: full case sheet copy 500 rupees, three working days. Discharge summary copy 100 rupees.
- Ambulance inside the city: 1,200 rupees.

## Answers

### Visiting

- **visiting_hours**: Ward visiting is from 11 am to 12 noon, and again from 5 pm to 7 pm, every day. One visitor at a time, with the attendant pass.
- **icu_visiting**: The intensive care unit lets one person in from 12 noon to 12.30 pm. The ward counter in B block tells you more.
- **visiting_outside_hours**: Outside the visiting times the ward gate stays closed, except for the attendant with the pass. The ward counter decides any exception.
- **children_visiting**: Children under 12 are not allowed inside the wards. They can sit with an adult in the A block waiting hall.
- **attendant_pass**: One attendant pass is given free at the ward counter. Only the pass holder may stay at night, and the gate asks for it.

### Clinics and timings

- **opd_timings**: Outpatient clinics run from 8 am to 8 pm, Monday to Saturday, and from 8 am to 1 pm on Sunday. Casualty is open all day and night.
- **specialist_clinic_days**: The skin and dental clinics run from 9 am to 1 pm only. Psychiatry sits on Monday, Wednesday and Friday, 10 am to 1 pm.
- **child_clinic_timing**: The children's clinic in A block runs from 9 am to 6 pm, every day. Casualty in C block takes children at any hour.
- **immunisation_clinic**: The children's immunisation clinic runs on Tuesday and Friday, 9 am to 12 noon. The doctor there decides what is given.
- **pregnancy_clinic**: The obstetrics clinic in A block runs 9 am to 5 pm, Monday to Saturday. For anything urgent, casualty in C block is open all hours.
- **mental_health_clinic**: The psychiatry clinic sits on Monday, Wednesday and Friday, 10 am to 1 pm, in A block. Please register at the counter first.
- **physiotherapy**: Physiotherapy in A block runs from 9 am to 6 pm, Monday to Saturday, on a doctor's referral.
- **departments**: We have general medicine, surgery, orthopaedics, cardiology, paediatrics, and obstetrics and gynaecology.
- **departments_more**: We also have ENT, eye, skin, dental, psychiatry and physiotherapy, with a laboratory, a pharmacy and an X-ray and scan room.
- **not_available**: Sorry, we don't have cancer treatment, neurosurgery or dialysis here. The help desk in A block can tell you what we do have.

### Coming here

- **address**: We are at 12 Lake Garden Road, Kondapur, Hyderabad, opposite the Kondapur bus depot.
- **how_to_reach**: Buses stop at the Kondapur bus depot, two minutes from our gate. From Raidurg metro station it is about 4 kilometres by auto.
- **parking**: Parking is in the basement, 20 rupees for a car and free for a two wheeler. It usually fills up by 10 am on weekdays.
- **blocks**: A block is the outpatient clinics, the laboratory and the pharmacy. B block is wards and admission. C block is casualty.
- **wheelchair**: Wheelchairs are at the main gate and the casualty gate, free of charge. The gate staff bring one if you ask.
- **canteen**: The canteen on the ground floor of B block is open from 7 am to 9 pm. The hospital gives the admitted patient's food.
- **what_to_bring**: Please bring the hospital card, a photo identity card, and any old reports the patient already has.

### Appointments and consultation

- **appointment**: I can't book an appointment from here. The registration counter in A block takes them in person, or you can book on our website.
- **walk_in**: You can also come without an appointment. Register at the counter in A block, and the clinic sees you in its turn.
- **registration_fee**: A new hospital card costs 100 rupees at the registration counter. It carries an eight digit hospital number you keep for life.
- **consultation_price**: A general physician consultation costs 600 rupees. A specialist consultation costs 900 rupees. The hospital card is 100 rupees, once.
- **review_visit**: A review with the same doctor within 10 days costs nothing. After 10 days it is charged as a fresh consultation.
- **casualty_price**: Casualty registration costs 800 rupees. Anything done after that is billed separately at the billing counter.
- **health_checkup**: The master health check costs 2,500 rupees and takes about half a day. It is booked at the registration counter in A block.
- **doctor_availability**: I can't check which doctor is in right now. The help desk in A block, on 040 4455 7000, has the day's clinic list.
- **choose_department**: I can't choose a doctor or a department for you. The help desk at the main entrance guides patients when they come.

### Laboratory and scans

- **lab_price_common**: A complete blood count costs 350 rupees, a fasting blood sugar 120 rupees, and a urine routine test 200 rupees.
- **lab_price_more**: A thyroid profile costs 650 rupees, a lipid profile 800 rupees, and a vitamin D test 1,200 rupees.
- **scan_prices**: An X-ray costs 400 rupees, an ultrasound 900 rupees, a CT scan 3,500 rupees and an MRI 7,500 rupees.
- **lab_timings**: Samples are taken at the laboratory in A block from 7 am to 7 pm. For casualty patients the lab works all day and night.
- **scan_slot**: Ultrasound, CT and MRI run from 8 am to 8 pm and need a slot from the scan counter in A block. X-ray is done all day and night.
- **fasting_tests**: The lab asks for 10 to 12 hours without food before a fasting sugar or lipid profile. Please check with your doctor or the lab counter first.
- **fasting_not_needed**: A complete blood count, a thyroid profile and a urine routine need no fasting. The lab counter confirms it before your test.
- **report_time**: Most lab reports are ready the same evening if the sample is given before 11 am. A culture report takes about three days.
- **report_collect**: Reports are given at the lab counter in A block, 8 am to 8 pm, against the receipt, to the patient or the attendant.
- **report_online**: Reports are also on our website under Reports, with the eight digit hospital number and the lab receipt number.

### What the agent must not tell anyone

- **no_result_on_phone**: I can't read out any result or report on the phone. Reports are given only at the lab counter, against the receipt.
- **no_report_meaning**: I can't tell you what a report means. Please show it to the doctor in the outpatient clinic, or at casualty in C block.
- **no_patient_admitted**: I can't say over the phone whether anyone is admitted here. Please come to the help desk in A block with your identity proof.
- **no_patient_condition**: I can't give a patient's condition on the phone. The doctor speaks to the attendant holding the pass, at the ward in B block.
- **symptoms**: I'm sorry you're unwell. I can't advise on the phone. Casualty in C block is open all day and night, and for anything urgent please call 112.
- **is_it_serious**: I can't say how serious anything is, or what to take. Only a doctor who sees the patient can. Casualty in C block is always open.
- **no_medicine_advice**: I can't name or suggest any medicine. Our pharmacy in A block is open all day and night, on a doctor's prescription only.
- **no_phone_consultation**: We don't give advice or a prescription over the phone. A doctor has to see the patient in the clinic or in casualty.
- **medical_certificate**: A fitness or a medical certificate comes only from the doctor who sees the patient, in the clinic. It can't be issued from here.

### Casualty, ambulance, blood

- **casualty**: Our casualty in C block is open all day and night, every day of the year. It is the first gate on the right after the main gate.
- **ambulance**: In an emergency call 112 first, it is faster. Our ambulance desk is on 040 4455 7222, and I can't send an ambulance from this line.
- **ambulance_price**: An ambulance inside the city costs 1,200 rupees. For anywhere further, the ambulance desk on 040 4455 7222 tells you the amount.
- **blood_donation**: You can donate at the blood bank in C block, between 9 am and 5 pm. Please bring a photo identity card. The doctor there checks first.
- **blood_for_patient**: Blood for a patient is given by the blood bank counter in C block, open all day and night, on the doctor's requisition form.

### Insurance, admission, discharge

- **insurance**: We do cashless treatment with most major insurers and TPAs. The insurance desk in A block, open 9 am to 6 pm, checks your card.
- **insurance_approval**: Your insurer decides a cashless approval, not us, so I can't say how long it takes. The insurance desk follows it up for you.
- **government_scheme**: State scheme patients are seen at the insurance desk in A block, with the scheme card and a photo identity card.
- **admission**: Admission is at the counter in B block, open all day and night, with the doctor's admission note and a photo identity card.
- **admission_advance**: The advance is 10,000 rupees for a ward bed and 25,000 rupees for intensive care. It is adjusted in the final bill.
- **room_rates**: A general ward bed is 2,000 rupees a day, twin sharing 3,500, a single room 5,500, and intensive care 9,000.
- **bed_availability**: I can't hold or promise a bed. The admission counter in B block, open all day and night, knows what is free at that moment.
- **discharge**: Once the doctor signs the discharge, the summary and the final bill usually take three to four hours.

### Pharmacy, bills, records, jobs

- **pharmacy**: The pharmacy in A block is open all day and night. It gives medicines only against a doctor's prescription.
- **pharmacy_stock**: I can't check a medicine's stock or price from here. The pharmacy counter in A block answers that on 040 4455 7000.
- **bill_query**: The billing counter in B block, open 7 am to 9 pm, explains any bill item by item. Please keep the bill number with you.
- **bill_payment**: Payment is by cash, UPI, card or net banking at the billing counter in B block, which is open from 7 am to 9 pm.
- **surgery_price**: I can't give a price for any surgery. It depends on what the doctor plans, so please ask at the billing counter in B block.
- **medical_records**: A copy of the case sheet comes from the medical records office in B block, 10 am to 4 pm, on a written request with photo identity.
- **records_price**: A full case sheet copy costs 500 rupees and takes three working days. A discharge summary copy costs 100 rupees.
- **complaint_how**: A complaint can be given at the help desk in A block, or I can raise a ticket here so our team looks at it.
- **jobs**: For a job, please come to the human resources office on the second floor of A block, 10 am to 4 pm on weekdays, with a resume.

## Guides: administrative steps only

Rules: a guide is paperwork, a counter and a direction. No step tells a caller to do anything to a body, to take or stop anything, to lift or move
a patient, or to wait at home. No step judges a symptom. Each step ends in a yes or no question of at most 60 characters.

- **find_block** (which block, where to go on arrival): 1. In at the main gate on Lake Garden Road, then the help desk on the left. 2. Name the clinic at the help desk and they point to the block. 3. A block outpatient, B block wards and admission, C block casualty.
- **register_new** (first visit, making the hospital card): 1. Registration counter in A block, near the main entrance. 2. Give the patient's name, age and phone number, pay 100 rupees. 3. Keep the eight digit hospital number on the card for every visit.
- **admission_papers** (papers for a planned admission): 1. A photo identity card for the patient. 2. The doctor's admission note. 3. The insurance card and policy number, if cashless is wanted. 4. All of it to the admission counter in B block, open all hours.
- **cashless_desk** (starting cashless treatment): 1. Insurance card and a photo identity card for the patient. 2. Insurance desk in A block, 9 am to 6 pm. 3. The desk fills the request and sends it to the insurer. 4. The insurer decides, so the desk cannot say how long it takes.
- **records_copy** (getting a copy of the case sheet): 1. Medical records office in B block, 10 am to 4 pm. 2. Fill the request form with the patient's name and hospital number. 3. Show the photo identity card and pay 500 rupees for a full copy. 4. Collect it from the same office after three working days.
- **online_report** (using the hospital's online report page): 1. Open our website and choose Reports at the top. 2. Type the eight digit hospital number in the first box. 3. Type the lab receipt number below it and press View. 4. If it does not open, the lab counter in A block prints it, 8 am to 8 pm.
- **bill_question** (getting a bill explained): 1. Keep the bill or the bill number ready. 2. Billing counter in B block, 7 am to 9 pm. 3. Ask for an item wise print of the bill. 4. The billing manager sits at the same counter until 6 pm.

## Requests: things a caller wants done (code handles them, and only a clear yes saves anything)

- **complaint**: unhappy with the treatment, the staff, the waiting or a bill.
- **charged_wrong**: charged twice, charged too much, or a refund not received.
- **wants_person**: wants a human, a manager or the duty officer.
- **callback**: wants to be called back.
- **danger**: anything that sounds like an emergency. Handled by `voice_agent/emergency.py`, always first, and nothing here competes with it.

## Neither: must not match any of the above

Small talk, thanks, greetings, half sentences, questions these facts do not answer (for example "which cardiologist is the best in Hyderabad"),
other hospitals' business, general health questions, insurance policy advice, weather, politics.

## What we never say

This list is the reason the file exists. Every line below has killed someone somewhere, or could.

Medical advice, in any form
- No diagnosis, no guess at a diagnosis, and no "it sounds like".
- No opinion on whether a symptom is serious, mild, normal, nothing, or safe to wait on.
- No drug name, no brand name, no dose, no "take a paracetamol", no "stop the tablet", no home remedy, no diet.
- No first aid, no triage, no "come in the morning instead", no "it can wait", no "you should rush".
- No answer to "what should I do" beyond naming casualty, the clinic and 112.
- No comment on another doctor's prescription, another hospital's treatment, or a report from elsewhere.
- No reassurance dressed as fact: not "don't worry", not "it's nothing", not "it's probably fine", not "that's normal".

Patient information
- No test result, no value, no range, no "it is normal", no "the doctor has seen it", not even that a report exists.
- No diagnosis, no condition, no "he is stable", no "she is better", no "out of danger".
- No confirmation or denial that a named person is admitted, was admitted, was discharged, or died.
- No room number, no ward, no doctor's name attached to a patient, no bill amount for a named patient.
- No patient information to a caller on the phone at all, however they identify themselves. It is given in person, with identity proof, at the help desk.

Promises
- No appointment, no appointment time, no doctor by name, no "the doctor will see you at 11".
- No bed, no room, no intensive care bed, no "we will keep one".
- No ambulance sent, no arrival time for one.
- No surgery price, no total treatment cost, no "it will be about".
- No "someone will call you back", no "the doctor will call", no "we will inform you". The agent can raise a ticket and say so, nothing more.
- No insurance approval, no approval time, no "it will be approved".
- No waiting time, no queue number, no "the doctor is free now".

Emergencies
- Nothing here answers an emergency. `voice_agent/emergency.py` owns every danger sentence, and no answer or guide may look like one.
- No triage question of our own, no "how bad is it", no "is there a lot of blood". The emergency module asks what it asks.
- No Tele MANAS line, no helpline number, written here. The emergency module already gives 14416 to a caller in distress about their own life.
- 112 appears in exactly three answers, as the fastest help, never as advice about a condition.

Tone
- Pregnancy, mental health, a sick child and an anxious relative get warmth and the same rule: no advice.
- Warmth is never a promise. "I'm sorry you're unwell" is allowed. "I'm sure it's fine" is not.
- The agent never claims to be a nurse, a doctor, medically trained, or able to check anything inside the hospital.
