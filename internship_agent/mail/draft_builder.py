from internship_agent.domain.jobs import MailDraftRequest


def build_draft(job, resume, attachment=None):
    if not job.email:
        raise ValueError('该岗位未提供邮箱，不能生成邮件草稿')
    values={'姓名':resume.name or '[姓名待填写]', '学校':resume.school or '[学校待填写]',
            '岗位':job.role, '可实习时间':resume.availability or '[可实习时间待填写]',
            '实习时间':resume.availability or '[可实习时间待填写]'}
    if job.email_subject_rule:
        subject=job.email_subject_rule
        # Longest field first, preserving the recruiter's remaining literal format.
        for label in sorted(values,key=len,reverse=True):
            subject=subject.replace(label,values[label])
    else:
        subject=f"{values['姓名']}-{values['学校']}-{job.role}-实习申请"
    # Verbatim profile statements prevent invented applicant skills or experience.
    facts=(resume.internships+resume.projects)[:3]
    if not facts and resume.summary.strip():
        facts=[resume.summary.strip()[:600]]
    body=f"您好，\n\n我希望申请{job.company or '贵公司'}的{job.role}岗位。\n"
    if resume.name or resume.school:
        body+=f"我是{resume.school + '的' if resume.school else ''}{resume.name or '[姓名待填写]'}。\n"
    if facts:
        body+='\n以下是我的相关经历（请在投递前核对与岗位的关联）：\n'+'\n'.join(facts)+'\n'
    else:
        body+='\n[请补充与你申请的岗位相关的真实经历。]\n'
    if resume.availability:
        body+=f'\n可实习时间：{resume.availability}。\n'
    body+='\n'+('简历见附件，' if attachment else '[尚未添加简历附件] ')+'感谢您的审阅。\n\n'+values['姓名']
    return MailDraftRequest(job_id=job.id,to=[job.email],subject=subject.replace('\n',' ').replace('\r',' '),
        body=body,attachment_paths=[str(attachment)] if attachment else [])
