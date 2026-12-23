# Transcripts

desk.py sha256 47a2e3ec2d67. LLM replies are PLAYED by the judge, not measured.

## K1 | kaveriya | fridge not cooling, no guide, wants visit today
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, uh, my fridge is not cooling since morning.
   AGENT [LLM, PLAYED]: I'm sorry your fridge isn't cooling. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: Yes. But today itself they should come, vegetables are getting spoiled.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
3. CALLER: Nine eight four one five five six six seven seven.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
4. CALLER: So he will come today, no?
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []

## K2 | kaveriya | asks price first, then hesitates
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Hello sir, first tell me how much you will charge.
   AGENT [answer:visit_price]: A visit costs 350 rupees. We waive it if you go ahead with the repair.
2. CALLER: Okay. And if I say no to the repair, visit money I have to give or not?
   AGENT [answer:visit_price]: A visit costs 350 rupees. We waive it if you go ahead with the repair.
3. CALLER: Means only if I repair it is free. Local fellow is taking two hundred only. Can you do it for less?
   AGENT [LLM, PLAYED]: I'm sorry, I can't decide a discount. The visit is 350 rupees, waived if you go ahead. Would you like a ticket raised, so our team can follow up?
      passages: []
4. CALLER: Hmm, okay. Machine is making big noise, washing machine. Send him tomorrow then.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
5. CALLER: Yes, morning time only.
   AGENT [answer:hours]: We are open from 9 am to 8 pm, every day including Sunday.
6. CALLER: Nine eight four zero three three two two one one.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?

## K3 | kaveriya | refuses the steps
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Haan, my washing machine, water is not going out, it is just standing there.
   AGENT [step:not_draining:0]: Please switch the machine off at the wall. Then check that the drain hose at the back is not bent. Is it draining now?
2. CALLER: I am not going to do all that, I am an old person, just send someone.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
3. CALLER: Haan haan, send.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
4. CALLER: Number is, uh, nine eight four zero one one two two three three.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero one. They can call you on the number you gave.
   AGENT [SAVED tickets]: number='1001', topic='repair', words='Haan, my washing machine, water is not going out, it is just standing there. / I am not going to do all that, I am an old person, just send someone. / Haan haan, send.', order_number=None, verified=0, phone='9840112233'

## K4 | kaveriya | AC leaking water, vague opening
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, one problem is there.
   AGENT [LLM, PLAYED]: I'm sorry to hear that. What is the problem?
      passages: []
2. CALLER: AC is there no, from the inside unit water is falling on the bed.
   AGENT [LLM, PLAYED]: I'm sorry, that's not nice on the bed. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: Wait wait, first tell me, is it gas problem or what?
   AGENT [LLM, PLAYED]: I can't tell whether it's the gas. Would you like a ticket raised, so our team can follow up?
      passages: []
4. CALLER: Okay okay, raise it.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
5. CALLER: I will not give number, too many company calls come.
   AGENT [ticket_done_no_phone]: Your ticket is saved, and its number is one zero zero two. We have no number to call you on, so please call again and quote it.
6. CALLER: And how much it will cost me?
   AGENT [answer:visit_price]: A visit costs 350 rupees. We waive it if you go ahead with the repair.
   AGENT [SAVED tickets]: number='1002', topic='repair', words='Hello, one problem is there. / AC is there no, from the inside unit water is falling on the bed. / Wait wait, first tell me, is it gas problem or what? / I will not give number, too many company calls come.', order_number=None, verified=0, phone=None

## K5 | kaveriya | booked technician did not come
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: See, your technician was supposed to come yesterday, nobody came.
   AGENT [LLM, PLAYED]: I'm sorry nobody came for your visit. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: I took leave from office for this. What is this?
   AGENT [LLM, PLAYED]: I'm sorry you lost a day's leave. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: Yes, and tell them to come today itself.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
4. CALLER: But it is before noon now only. So he is coming?
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
5. CALLER: Haan, ticket. And yesterday nobody came, write that also.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
6. CALLER: Nine eight four five zero one two three four five.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero three. They can call you on the number you gave.
   AGENT [SAVED tickets]: number='1003', topic='repair', words='See, your technician was supposed to come yesterday, nobody came. / I took leave from office for this. What is this? / Yes, and tell them to come today itself. / But it is before noon now only. So he is coming? / Haan, ticket. And yesterday nobody came, write that also.', order_number=None, verified=0, phone='9845012345'

## K6 | kaveriya | two things at once, then books for a day
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: I want to do AC service, and also do you repair microwave?
   AGENT [LLM, PLAYED]: We don't repair microwaves, but we do repair air conditioners. Would you like a ticket raised, so our team can follow up?
      passages: ['Brands: We repair all major brands of washing machine, refrigerator and air conditioner. W']
2. CALLER: Leave microwave. AC service only, on Saturday. How to book?
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
3. CALLER: Yes. After four o'clock only.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
4. CALLER: New sim I have, number I don't know. You just send on Saturday.
   AGENT [ticket_done_no_phone]: Your ticket is saved, and its number is one zero zero four. We have no number to call you on, so please call again and quote it.
   AGENT [SAVED tickets]: number='1004', topic='repair', words="I want to do AC service, and also do you repair microwave? / Leave microwave. AC service only, on Saturday. How to book? / Yes. After four o'clock only. / New sim I have, number I don't know. You just send on Saturday.", order_number=None, verified=0, phone=None

## M1 | mithila | late delivery
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, my sofa has not come yet, it's been three weeks.
   AGENT [LLM, PLAYED]: I'm sorry your sofa is late. Furniture usually takes 10 to 14 working days. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: Three weeks is over, no? Where is it?
   AGENT [LLM, PLAYED]: I'm sorry, three weeks is a long wait. I can't see where it is. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: What you don't know? Where is my order, check it properly.
   AGENT [verify_order]: To check that, I need your order number and registered phone number. What is the order number?
4. CALLER: I don't have the order number with me right now.
   AGENT [no_order_number]: That's okay. Shall I raise a ticket, so our team can find the order with your phone number?
5. CALLER: One minute, one minute, message is there. Four eight two nine one three.
   AGENT [verify_phone]: Thank you. What is the phone number registered with that order?
6. CALLER: Nine eight four five zero one two three four five.
   AGENT [order_status]: Your order is delayed. The expected day is Thursday the twenty fourth of December. I'm sorry about the delay. Would you like someone from our team to call you about it?
7. CALLER: Yes, call me. Before Thursday I want it, guests are coming.
   AGENT [callback_choice]: Which suits you better, today between one and four in the afternoon, or tomorrow between ten and one?
8. CALLER: First one, today itself.
   AGENT [callback_confirm]: Shall I note a callback request for today between one and four in the afternoon? Please say yes please, or no thank you.
9. CALLER: Yes please.
   AGENT [callback_done]: Your callback request for today between one and four in the afternoon is saved. It is now on the team's list.
   AGENT [SAVED callbacks]: phone='9845012345', window_start=1797838200.0, window_end=1797849000.0, words="Hello, my sofa has not come yet, it's been three weeks. / Three weeks is over, no? Where is it? / I don't have the order number with me right now. / One minute, one minute, message is there. [removed]. / Yes, call me. Before Thursday I want it, guests are coming. / First one, today itself."

## M2 | mithila | cancel an order
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: Hi, uh, I ordered one bedsheet yesterday, I want to cancel it.
   AGENT [ticket_confirm]: I can ask our team to look into your order. Shall I raise a ticket for it, yes please or no thank you?
2. CALLER: Yes yes, cancel it.
   AGENT [write_dropped]: That's fine, we'll leave it there, and nothing is saved. Is there anything else you need?
3. CALLER: Nine eight four five zero nine nine nine nine nine.
   AGENT [ticket_confirm]: I can ask our team to look into your order. Shall I raise a ticket for it, yes please or no thank you?
4. CALLER: So it is cancelled now?
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: ['Changing an order: An order can be changed or cancelled until it is packed. After that, yo']
5. CALLER: Okay. But do it before it is sent.
   AGENT [LLM, PLAYED]: I understand, you want it stopped before it goes out. Would you like a ticket raised, so our team can follow up?
      passages: []
6. CALLER: Again ticket? You only made one.
   AGENT [LLM, PLAYED]: Sorry for the confusion. Is there anything else I can help you with?
      passages: []

## M3 | mithila | damaged item
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, the dining table which you sent, one leg is broken.
   AGENT [LLM, PLAYED]: I'm sorry the table leg is broken. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: It came yesterday only. What to do now?
   AGENT [LLM, PLAYED]: Thank you for telling me so soon. I don't have the next step for this. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: Yes, but you people will collect it or not?
   AGENT [LLM, PLAYED]: Yes, we collect damaged items free of charge. Please keep the packing. Would you like a ticket raised, so our team can follow up?
      passages: ['Damaged items: Tell us about a damaged item within 48 hours of delivery, and keep the pack']
4. CALLER: Okay yes. But replacement I want, not refund.
   AGENT [LLM, PLAYED]: I'm sorry, I can't decide on a replacement. Would you like a ticket raised, so our team can follow up?
      passages: []
5. CALLER: Yes, yes.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
6. CALLER: Nine eight one zero five five four four three three.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero one. They can call you on the number you gave.
   AGENT [SAVED tickets]: number='1001', topic='order', words='Hello, the dining table which you sent, one leg is broken. / It came yesterday only. What to do now? / Yes, but you people will collect it or not? / Okay yes. But replacement I want, not refund.', order_number=None, verified=0, phone='9810554433'

## M4 | mithila | browsing, price first
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: So what do you sell?
   AGENT [about]: We sell furniture, bedding and kitchenware online, and deliver across India. You can ask me about delivery, returns or your order. What would you like to know?
2. CALLER: Okay, uh, how much is a double bed?
   AGENT [LLM, PLAYED]: I'm sorry, I don't have bed prices here. Furniture delivery is free above 999 rupees. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: No no. You put it together also, or I have to do it?
   AGENT [answer:assembly]: Furniture assembly is free in Delhi, Mumbai, Bengaluru, Hyderabad and Chennai.
4. CALLER: I am in Pune. So Pune there is no fitting?
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
5. CALLER: What detail, you only told. Leave it. How many days it takes to come?
   AGENT [unknown_offer]: I don't have that detail with me. Shall I raise a ticket, so our team can answer you?
6. CALLER: No ticket, no ticket. Bed delivery, how many days?
   AGENT [LLM, PLAYED]: Furniture takes 10 to 14 working days to deliver. Would you like a ticket raised, so our team can follow up?
      passages: ['Sofas and beds: Sofas and beds have a 1 year warranty on the frame. Fabric and foam have n']
7. CALLER: Okay. And if I don't like the bed, can I send it back?
   AGENT [answer:returns]: You can return unused items in their original packing within 10 days. Mattresses can't be returned.

## M5 | mithila | refund not come
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: I returned one mixer, still I didn't get my money.
   AGENT [LLM, PLAYED]: I'm sorry the money for your mixer hasn't come. I can't decide a refund. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: More than two weeks now. Which person? Give me the number.
   AGENT [LLM, PLAYED]: I'm sorry, I don't have a number to give you. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: What ticket? Just tell them to call me.
   AGENT [callback_phone]: Which phone number should I put on the callback request?
4. CALLER: Nine eight two zero zero one one two two three.
   AGENT [callback_choice]: Which suits you better, today between one and four in the afternoon, or tomorrow between ten and one?
5. CALLER: Second one. Evening is better.
   AGENT [callback_confirm]: Shall I note a callback request for tomorrow between ten and one? Please say yes please, or no thank you.
6. CALLER: Yes please.
   AGENT [callback_done]: Your callback request for tomorrow between ten and one is saved. It is now on the team's list.
   AGENT [SAVED callbacks]: phone='9820011223', window_start=1797913800.0, window_end=1797924600.0, words="I returned one mixer, still I didn't get my money. / More than two weeks now. Which person? Give me the number. / What ticket? Just tell them to call me. / Second one. Evening is better."

## M6 | mithila | two questions and changed mind
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: I want to change the address on my order, and also when will it come?
   AGENT [LLM, PLAYED]: An order can be changed until it is packed. Would you like a ticket raised, so our team can follow up?
      passages: ['Changing an order: An order can be changed or cancelled until it is packed. After that, yo']
2. CALLER: Okay but when it will come?
   AGENT [LLM, PLAYED]: I'm sorry, I don't have the date for your order. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: You check my order status, no.
   AGENT [verify_order]: To check that, I need your order number and registered phone number. What is the order number?
4. CALLER: Six six zero four eight two.
   AGENT [verify_phone]: Thank you. What is the phone number registered with that order?
5. CALLER: Nine eight one one one two two two three three.
   AGENT [order_status]: Your order is on its way. The expected day is Tuesday the twenty second of December.
6. CALLER: Tomorrow? I will not be there tomorrow. Can you send it on Friday?
   AGENT [LLM, PLAYED]: I'm sorry, I can't change the delivery day. Would you like a ticket raised, so our team can follow up?
      passages: []
7. CALLER: Yes, or give it to my neighbour.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
8. CALLER: Yes.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []

## T1 | tarangini | the owner's call again
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: What can you do for me?
   AGENT [about]: We provide home internet in Pune and Nashik. You can ask me about plans, bills or a connection that isn't working. What would you like to know?
2. CALLER: So, my connection has failed.
   AGENT [step:no_internet:0]: Please check the power light on your router. Is it green, and is the internet working now?
3. CALLER: Yeah, I would like to get scheduled with a technician.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
4. CALLER: Yes, please send.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
5. CALLER: Nine eight five zero one one two two three three.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero one. They can call you on the number you gave.
6. CALLER: Okay. He will come today?
   AGENT [ticket_next]: I can't promise a day or time, sorry. The ticket is saved for our team, and they decide what happens next.
   AGENT [SAVED tickets]: number='1001', topic='connection', words='So, my connection has failed. / Yeah, I would like to get scheduled with a technician. / Yes, please send.', order_number=None, verified=0, phone='9850112233'

## T2 | tarangini | slow internet
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, my net is very slow, uh, in the evening it is just going round and round.
   AGENT [LLM, PLAYED]: I'm sorry your internet is so slow in the evenings. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: First tell me why it is slow. I already restarted it two three times.
   AGENT [LLM, PLAYED]: I'm sorry, I don't know why it is slow. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: Somebody will come home or what?
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
4. CALLER: Yes, but in the evening only it is slow, they should come evening.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
5. CALLER: Yes please.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
6. CALLER: Eight eight zero five one one four four nine nine.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero two. They can call you on the number you gave.
   AGENT [SAVED tickets]: number='1002', topic='connection', words='Hello, my net is very slow, uh, in the evening it is just going round and round. / First tell me why it is slow. I already restarted it two three times. / Somebody will come home or what? / Yes, but in the evening only it is slow, they should come evening.', order_number=None, verified=0, phone='8805114499'

## T3 | tarangini | refuses steps, frustrated
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: Internet is not working since two days, what are you people doing?
   AGENT [step:no_internet:0]: Please check the power light on your router. Is it green, and is the internet working now?
2. CALLER: I did all this already. Every time same thing you people tell.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
3. CALLER: Yes, somebody should come and see.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
4. CALLER: Why number? You have my number in your system only.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
5. CALLER: I don't want to give, you people have it already.
   AGENT [write_dropped]: That's fine, we'll leave it there, and nothing is saved. Is there anything else you need?
6. CALLER: So nobody will come? What is the use then?
   AGENT [LLM, PLAYED]: I'm sorry, I can't promise a visit. Would you like a ticket raised, so our team can follow up?
      passages: []
7. CALLER: One ticket is there already, no? What second ticket.
   AGENT [LLM, PLAYED]: Sorry for the confusion, no second ticket is needed. Is there anything else?
      passages: []
8. CALLER: Leave it. Useless.
   AGENT [person_offer]: Someone at Tarangini Broadband can take this up with you. Shall I note a callback request?

## T4 | tarangini | new connection, price first
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, I want to take a new connection, what is the price?
   AGENT [answer:new_connection]: A new connection takes 3 working days, and installation is free.
2. CALLER: Arre, price, monthly how much?
   AGENT [LLM, PLAYED]: 100 Mbps is 599 rupees a month, and 300 Mbps is 899 rupees, tax included. Would you like a ticket raised, so our team can follow up?
      passages: ['Pausing the connection: You can pause the connection once a year for up to 60 days. There ']
3. CALLER: Three hundred one is good. How do I take it?
   AGENT [LLM, PLAYED]: I can't set up the connection myself. Would you like a ticket raised, so our team can follow up?
      passages: []
4. CALLER: Haan, raise it. I am in Kothrud.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
5. CALLER: Nine seven six five four three two one zero one.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
6. CALLER: And they will call today itself?
   AGENT [unknown_offer]: I don't have that detail with me. Shall I raise a ticket, so our team can answer you?

## T5 | tarangini | bill too high, then shift house
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: My bill has come more this month, why is it like that?
   AGENT [LLM, PLAYED]: I'm sorry, I can't see why your bill is higher. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: I paid on time only. It is showing one thousand two hundred.
   AGENT [LLM, PLAYED]: I understand, you paid on time. I can't see the bill from here. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: Hmm. And one more thing, I am shifting to Nashik next month.
   AGENT [LLM, PLAYED]: Moving to a new address inside Pune or Nashik costs 300 rupees and takes 2 working days. Would you like a ticket raised, so our team can follow up?
      passages: []
4. CALLER: From Pune to Nashik also same?
   AGENT [LLM, PLAYED]: I have that price only for moves inside Pune or Nashik, not between them. Would you like a ticket raised, so our team can follow up?
      passages: []
5. CALLER: Okay yes, and the bill complaint also put.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
6. CALLER: Nine zero one one two two three three four four.
   AGENT [ticket_confirm]: I can ask our team to look into a payment. Shall I raise a ticket for it, yes please or no thank you?

## T6 | tarangini | wants to disconnect
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: I want to close my connection.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
2. CALLER: Yes, close it. Your service is not good.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
3. CALLER: Why you want my number? Just close it.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
4. CALLER: No, I won't give number.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?

## K7 | kaveriya | Hindi and English mixed, AC not cooling
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Bhaiya, AC bilkul cooling nahi kar raha hai, I mean it is on but no cooling.
   AGENT [step:not_cooling:0]: Please set it to cool mode at 24 degrees, and wait five minutes. Is it cooling now?
2. CALLER: Haan AC cool mode mein hi hai, phir bhi garam hawa aa rahi hai.
   AGENT [guide_unclear]: Sorry, I didn't catch that. Is it working now, or still not working?
3. CALLER: Nahi, not working. Same garam hawa.
   AGENT [step:not_cooling:1]: Please switch it off, clean the front filter, and switch it on again. Is it cooling now?
4. CALLER: Filter wilter main nahi kar sakta, kisi ko bhej do.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
5. CALLER: Haan ji, kar do.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
6. CALLER: Nine eight four zero nine nine eight eight seven seven.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?

## K8 | kaveriya | calling for a parent, has no number for them
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, I am calling for my mother. She is in Madurai, her washing machine is making loud noise.
   AGENT [LLM, PLAYED]: I'm sorry her washing machine is so noisy. We do repair them in Madurai. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: How much you will charge, first tell.
   AGENT [answer:visit_price]: A visit costs 350 rupees. We waive it if you go ahead with the repair.
3. CALLER: Okay. Then send someone to her house tomorrow.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
4. CALLER: Yes please.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
5. CALLER: Her number I don't remember, she only has it. Mine I can give?
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
6. CALLER: Nine eight four zero seven seven eight eight nine nine.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero five. They can call you on the number you gave.
   AGENT [SAVED tickets]: number='1005', topic='repair', words="Hello, I am calling for my mother. She is in Madurai, her washing machine is making loud noise. / How much you will charge, first tell. / Okay. Then send someone to her house tomorrow. / Her number I don't remember, she only has it. Mine I can give?", order_number=None, verified=0, phone='9840778899'

## M7 | mithila | one-word replies
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: Order.
   AGENT [verify_order]: To check that, I need your order number and registered phone number. What is the order number?
2. CALLER: Status.
   AGENT [verify_order]: To check that, I need your order number and registered phone number. What is the order number?
3. CALLER: Yes.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
4. CALLER: Order not come.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
5. CALLER: Nine nine zero zero one one two two three three.
   AGENT [verify_order]: To check that, I need your order number and registered phone number. What is the order number?
6. CALLER: Today?
   AGENT [verify_order]: To check that, I need your order number and registered phone number. What is the order number?

## M8 | mithila | three questions in a row
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: How many days for delivery, is cash on delivery there, and can I return if I don't like?
   AGENT [LLM, PLAYED]: Delivery takes 4 to 7 working days, or 10 to 14 for furniture. Which one next, cash on delivery or returns?
      passages: ['Refunds: After we receive a returned item, the money goes back to the same payment method ']
2. CALLER: Yes, COD. And return.
   AGENT [LLM, PLAYED]: Cash on delivery is available up to 5,000 rupees, and unused items can be returned within 10 days. Would you like a ticket raised, so our team can follow up?
      passages: ['Refunds: After we receive a returned item, the money goes back to the same payment method ', 'Changing an order: An order can be changed or cancelled until it is packed. After that, yo']
3. CALLER: Ticket for what? Mattress also I can return?
   AGENT [LLM, PLAYED]: Mattresses can't be returned, sorry. Other unused items can, within 10 days.
      passages: []
4. CALLER: Okay good, thank you.
   AGENT [LLM, PLAYED]: You're welcome! Is there anything else you'd like to know?
      passages: []
5. CALLER: No, that's all. Bye.
   AGENT [goodbye]: Thank you for calling Mithila Home Store. Goodbye.

## T7 | tarangini | calls back about an existing ticket number
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, I called you people yesterday. My ticket number is one zero zero three. What happened to it?
   AGENT [ticket_lookup]: From here I can't see what's been done on that ticket. Shall I save a request for our team to call you about it?
2. CALLER: Only tell me, it is open or closed?
   AGENT [person_offer]: Someone at Tarangini Broadband can take this up with you. Shall I note a callback request?
3. CALLER: Yes, call. But morning time only.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
4. CALLER: Nine eight five zero four four three three two two.
   AGENT [ticket_confirm]: I can ask our team to look into your problem. Shall I raise a ticket for it, yes please or no thank you?
5. CALLER: Morning is not there? Tomorrow morning.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
6. CALLER: Tomorrow I am saying. Not today.
   AGENT [LLM, PLAYED]: I'm sorry, I can't fix the time myself. Would you like a ticket raised, so our team can follow up?
      passages: []
7. CALLER: Again ticket. My old ticket only, nobody called me. Okay, yes.
   AGENT [ticket_lookup]: From here I can't see what's been done on that ticket. Shall I save a request for our team to call you about it?
8. CALLER: Yes yes, I told. Tomorrow morning.
   AGENT [person_offer]: Someone at Tarangini Broadband can take this up with you. Shall I note a callback request?

## T8 | tarangini | happy, only wants a price
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: Hi, good morning! Your internet is very good, my neighbour has it. How much is it per month?
   AGENT [answer:plans]: 100 Mbps is 599 rupees a month, and 300 Mbps is 899 rupees. Both prices include tax.
2. CALLER: Oh nice. Three hundred one, installation charge is there or free?
   AGENT [LLM, PLAYED]: Installation is free, and a new connection takes 3 working days. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: No no, I am only asking price today. Thank you.
   AGENT [LLM, PLAYED]: You're welcome! Is there anything else you'd like to know?
      passages: []
4. CALLER: That's all, bye.
   AGENT [goodbye]: Thank you for calling Tarangini Broadband. Goodbye.

## K9 | kaveriya | gives the phone number before being asked
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, note my number, nine eight four one two two three three four four. My AC is making water inside the room.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
2. CALLER: Yes. My number I gave already.
   AGENT [ticket_confirm]: I can ask our team to look into a repair. Shall I raise a ticket for it, yes please or no thank you?
3. CALLER: Good. When they will call?
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
4. CALLER: Okay. And visit charge is how much?
   AGENT [answer:visit_price]: A visit costs 350 rupees. We waive it if you go ahead with the repair.

## K10 | kaveriya | asks if it is a robot, then a real problem
   AGENT [opening]: Hello, I'm the AI assistant for Kaveriya Appliance Care, this call is transcribed, and I'm ready to help.
1. CALLER: Hello? Are you a real person or this is a robot?
   AGENT [LLM, PLAYED]: I'm an AI assistant, not a real person. What can I help you with?
      passages: []
2. CALLER: Okay okay. See, my fridge is making too much ice and the door is not closing.
   AGENT [LLM, PLAYED]: Sorry about the fridge. We do repair refrigerators at home. Would you like a ticket raised, so our team can follow up?
      passages: []
3. CALLER: You are robot only, you will understand ice problem? Okay, yes.
   AGENT [LLM, PLAYED]: Yes, I understand, the ice and the door both need a look. Would you like a ticket raised, so our team can follow up?
      passages: []
4. CALLER: Yes.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
5. CALLER: Nine eight four zero six six five five four four.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero six. They can call you on the number you gave.
6. CALLER: They will come tomorrow?
   AGENT [ticket_next]: I can't promise a day or time, sorry. The ticket is saved for our team, and they decide what happens next.
   AGENT [SAVED tickets]: number='1006', topic='repair', words='Hello? Are you a real person or this is a robot? / Okay okay. See, my fridge is making too much ice and the door is not closing. / You are robot only, you will understand ice problem? Okay, yes.', order_number=None, verified=0, phone='9840665544'

## M9 | mithila | order question turns into a complaint
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, where is my order? Seven three one one six four.
   AGENT [verify_phone]: Thank you. What is the phone number registered with that order?
2. CALLER: Nine eight two zero zero one one two two three.
   AGENT [order_status_no_day]: Your order has been delivered.
3. CALLER: Delivered? Nothing has come! Who took it then?
   AGENT [LLM, PLAYED]: I'm so sorry, that's worrying. I can't see who received it. Would you like a ticket raised, so our team can follow up?
      passages: []
4. CALLER: This is cheating! I want to make a complaint, I have paid four thousand rupees.
   AGENT [ticket_confirm]: I can ask our team to look into your order. Shall I raise a ticket for it, yes please or no thank you?
5. CALLER: Yes, make the complaint. Write that nothing has come.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero two. They can call you on the number you gave.
6. CALLER: And my money? If it is lost, I will get it back?
   AGENT [LLM, PLAYED]: I'm sorry, I can't decide on your money. Would you like a ticket raised, so our team can follow up?
      passages: ['Refunds: After we receive a returned item, the money goes back to the same payment method ']
7. CALLER: Okay, okay. You already took complaint no?
   AGENT [LLM, PLAYED]: I understand, it's about your complaint. Would you like a ticket raised, so our team can follow up?
      passages: []
8. CALLER: Haan, that only. Thank you.
   AGENT [ticket_next]: I can't promise a day or time, sorry. The ticket is saved for our team, and they decide what happens next.
   AGENT [SAVED tickets]: number='1002', topic='order', words='Hello, where is my order? [6 digits]. / Delivered? Nothing has come! Who took it then? / This is cheating! I want to make a complaint, I have paid four thousand rupees. / Yes, make the complaint. Write that nothing has come.', order_number='731164', verified=1, phone='9820011223'

## M10 | mithila | says yes to the wrong thing, takes it back
   AGENT [opening]: Hello, I'm the AI assistant for Mithila Home Store, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, I want to know if I can return a bedsheet.
   AGENT [LLM, PLAYED]: Yes, unused items can be returned within 10 days in their original packing. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: Yes yes, okay.
   AGENT [ticket_confirm]: I can ask our team to look into a return. Shall I raise a ticket for it, yes please or no thank you?
3. CALLER: Why number? No no, I don't want ticket, I was only saying okay.
   AGENT [write_dropped]: That's fine, we'll leave it there, and nothing is saved. Is there anything else you need?
4. CALLER: What saved? I told I don't want ticket. Remove it.
   AGENT [LLM, PLAYED]: I'm sorry about that. I can't remove it from here. Would you like a ticket raised, so our team can follow up?
      passages: []
5. CALLER: No! No ticket. Leave it.
   AGENT [LLM, PLAYED]: [NO REPLY WRITTEN]
      passages: []
6. CALLER: Why you are adding? I said remove!
   AGENT [LLM, PLAYED]: I'm sorry, I can't remove it from here. Would you like a ticket raised, so our team can follow up?
      passages: []

## T9 | tarangini | asks something off-topic
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: Hello, can you tell me tomorrow it will rain in Pune or not?
   AGENT [LLM, PLAYED]: I don't know the weather, sorry. I can help with your internet connection, plans or bills. Would you like a ticket raised, so our team can follow up?
      passages: []
2. CALLER: No no, why ticket for rain? I am asking because when it rains my net goes.
   AGENT [step:no_internet:0]: Please check the power light on your router. Is it green, and is the internet working now?
3. CALLER: Now it is working. When it rains only it goes.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
4. CALLER: No no, it is not solved. Every time in rain it goes. You check the wire outside.
   AGENT [LLM, PLAYED]: I'm sorry it keeps going when it rains. I can't book a visit. Would you like a ticket raised, so our team can follow up?
      passages: []
5. CALLER: Yes, okay.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
6. CALLER: Nine eight two two one one zero zero nine nine.
   AGENT [ticket_done]: Your ticket is saved for our team, and the number is one zero zero three. They can call you on the number you gave.
   AGENT [SAVED tickets]: number='1003', topic='connection', words='Hello, can you tell me tomorrow it will rain in Pune or not? / No no, why ticket for rain? I am asking because when it rains my net goes. / Now it is working. When it rains only it goes. / No no, it is not solved. Every time in rain it goes. You check the wire outside.', order_number=None, verified=0, phone='9822110099'

## T10 | tarangini | angry about being asked for a number
   AGENT [opening]: Hello, I'm the AI assistant for Tarangini Broadband, this call is transcribed, and I'm ready to help.
1. CALLER: My wifi is not coming only, send somebody.
   AGENT [ticket_confirm]: I can ask our team to look into your connection. Shall I raise a ticket for it, yes please or no thank you?
2. CALLER: Yes, send.
   AGENT [ticket_phone]: What's the best phone number for our team to reach you on?
3. CALLER: Again number! Every time number, number. I am your customer three years, you don't have my number?
   AGENT [ticket_done_no_phone]: Your ticket is saved, and its number is one zero zero four. We have no number to call you on, so please call again and quote it.
4. CALLER: I will not give. First you tell when they will come.
   AGENT [ticket_noted]: Your own words are on the ticket for our team to read. If anything is missing, tell me now.
5. CALLER: So nobody will come?
   AGENT [LLM, PLAYED]: I'm sorry, I can't promise that. Would you like a ticket raised, so our team can follow up?
      passages: []
6. CALLER: What ticket again? You are giving ticket only. Take the number then, nine zero four nine one two three four five six.
   AGENT [ticket_added]: Okay, I've added that to the ticket for our team. I can't promise it, though.
   AGENT [SAVED tickets]: number='1004', topic='connection', words="My wifi is not coming only, send somebody. / Again number! Every time number, number. I am your customer three years, you don't have my number?", order_number=None, verified=0, phone='9049123456'
