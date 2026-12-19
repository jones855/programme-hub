"""Reusable Fuel Your Dream setup."""
from .core import db

REVIEW = [("Problem Identification", 15, "Does the applicant understand the problem?"),
          ("Business Idea and Solution", 20, "Is the solution relevant, practical and understandable?"),
          ("Innovation and Creativity", 15, "Something different or an improved approach?"),
          ("Market Potential", 15, "Realistic customers or beneficiaries?"),
          ("Feasibility", 15, "Can it be done with available resources?"),
          ("Passion and Commitment", 10, "Dedication and willingness to develop it?"),
          ("Quality of Submission", 10, "Complete, understandable and well presented?")]
PITCH = [("Pitch Delivery and Communication", 20, "Clear and confident?"),
         ("Problem and Solution", 20, "Explains both well?"),
         ("Business Model and Sustainability", 15, "Can it operate and sustain itself?"),
         ("Innovation and Differentiation", 15, "What sets it apart?"),
         ("Potential Impact", 15, "Benefit to customers, community or market?"),
         ("Q&A and Understanding of Venture", 15, "Answers questions with understanding?")]

# label, type, required, help, options, map_to, max_mb
FORM = [("Full name", "text", 1, "", "", "applicant_name", 10),
        ("Business or project name", "text", 1, "", "", "business", 10),
        ("WhatsApp number", "phone", 1, "Example: 0801 234 5678", "", "phone", 10),
        ("Email address", "email", 1, "", "", "email", 10),
        ("Age group", "select", 1, "", "Under 18\n18-24\n25-34\n35-44\n45 and above", "", 10),
        ("Location (town and state)", "text", 1, "", "", "location", 10),
        ("Application category", "radio", 1, "", "Existing business\nSkill or craft\nBusiness idea", "category", 10),
        ("Can you attend the live pitch in person?", "radio", 1, "The event is physical. Tell us early if you cannot travel.", "Yes\nNo, I would need to pitch virtually\nNot sure yet", "", 10),
        ("What problem does your venture solve?", "textarea", 1, "", "", "", 10),
        ("What is your solution or what do you do?", "textarea", 1, "", "", "", 10),
        ("What makes it different?", "textarea", 1, "", "", "", 10),
        ("Who are your customers or beneficiaries?", "textarea", 1, "", "", "", 10),
        ("What progress have you made so far?", "textarea", 1, "", "", "", 10),
        ("Pitch video (3-5 minutes)", "video", 1, "Upload a video or paste a link. Cover your venture, the problem, your solution, your progress and how the grant would help.", "", "", 200),
        ("How would the grant help? (document)", "file", 1, "PDF, Word or a clear photo.", "", "", 10),
        ("Support you need", "multiselect", 1, "", "Mentorship\nBusiness development\nMarketing\nNetworking\nFinancial management\nOther", "", 10),
        ("I confirm this information is true and I consent to its use for this programme", "consent", 1, "", "", "", 10),
        ("Signature (type your full name)", "text", 1, "", "", "", 10)]


def apply(pid):
    for i, (label, kind, req, help_, opts, map_to, mb) in enumerate(FORM):
        db().execute("INSERT INTO fields(programme_id,label,type,required,help,options,map_to,max_mb,position) VALUES(?,?,?,?,?,?,?,?,?)",
                     (pid, label, kind, req, help_, opts, map_to, mb, i + 1))
    for stage, rows in (("review", REVIEW), ("pitch", PITCH)):
        for i, (name, mx, guide) in enumerate(rows):
            db().execute("INSERT INTO criteria(programme_id,stage,name,max_score,guidance,position) VALUES(?,?,?,?,?,?)",
                         (pid, stage, name, mx, guide, i))
    db().commit()
