// Each entry describes the problem, its effect on this result, and a remedy.
const GUIDANCE = {
  POLICY_COVERAGE_UNKNOWN: ['必要税费类别尚未覆盖', '缺失规则不能按零税率或不适用处理，完整税费和单件贡献利润暂不输出。', '请维护人员补齐该类别的有效规则，或提供有来源、版本和有效期的明确不适用声明。'],
  POLICY_COVERAGE_PENDING: ['政策适用性待人工核验', '覆盖声明尚未确认，完整利润计算已阻止。', '请复核人员核实适用条件及证据，确认后重新测算。'],
  COVERAGE_CHECKLIST_UNAVAILABLE: ['该市场尚无已定义的覆盖清单', '目前覆盖闸门仅支持美国及德国直邮范围，不能确认其他范围的完整结果。', '请先由维护人员建立该范围的必要税费清单和依据。'],
  MISSING_HS_CODE: ['缺少 HS 编码', '系统无法确定商品适用的规则，税费和利润暂缺。', '核对商品规格，在「HS 编码候选」填写至少六位数字后重新测算。'],
  INVALID_HS_CODE_FORMAT: ['HS 编码格式无效', '该编码无法用于规则匹配。', '使用半角数字，分组时可在数字之间使用单个空格、点或连字符。'],
  INSUFFICIENT_HS_DETAIL: ['HS 编码位数不足', '现有位数无法确认适用的细分规则。', '核对商品规格并补充细分编码。请向关务人员确认，避免自行补零。'],
  MISSING_ORIGIN: ['缺少原产地', '缺少原产国，无法判断原产地条件。', '在「原产地代码」填写实际原产国的两位代码，例如 CN。'],
  INVALID_ORIGIN: ['原产地代码无效', '系统无法识别商品原产国。', '核对原产地，填写有效的两位国家代码。'],
  MISSING_TAXABLE_VALUE: ['缺少计税价格', '系统无法判断金额门槛或计算从价税费。', '补全「计税价格」和「计税币种」。已确认价值为零时填写 0。'],
  MISSING_TAXABLE_CURRENCY: ['缺少计税币种', '无法将已填金额与政策门槛比较。', '在「计税币种」填写该金额的三位币种代码。'],
  MISSING_VAT_RECOVERABILITY: ['进口 VAT 抵扣情况待确认', '抵扣情况影响计入贡献成本的 VAT 金额，利润暂缓计算。', '核实抵扣凭证，在「进口 VAT 抵扣」选择可抵扣或不可抵扣后重算。'],
  CONFLICTING_RULES: ['政策规则冲突', '同一费用命中多条规则，当前结果无法采用其中任何一条。', '请政策维护人员核对冲突规则的版本、有效期和适用范围，确认后重算。'],
  NO_APPLICABLE_RULE: ['未找到适用的政策规则', '当前政策库无法为这次输入提供税费和利润金额。', '核对市场、基准日、原产地、HS 和计税价格，必要时请维护人员确认政策覆盖。'],
  NOT_COMPUTABLE: ['无法计算', '当前条件不足以给出可靠金额。', '核对输入和规则依据，补齐缺失事实后重算。若仍失败，请提供错误码和快照 ID。'],
  unattainable_margin: ['当前目标无可行售价', '在当前成本、税费和逐项分币舍入规则下，已确认不存在满足该求价目标的正售价。其他已算出的金额可单独查看。', '核对平台、广告、退货费率及目标利润率，再评估可行售价。'],
  NO_MATCHED_DUTY_FOR_OVERRIDE: ['没有可调整的从价关税规则', '假设税率无法应用到当前情景。', '检查情景日期及适用政策，或清空假设税率后重算。'],
  MISSING_MEMBER_VAT_RULE: ['未找到适用的成员国 VAT 规则', '所选成员国缺少对应规则，税费需复核。', '核对成员国并请维护人员确认该国的政策覆盖。'],
  CURRENCY_MISMATCH: ['币种不一致', '税费和成本无法在同一币种下计算。', '核对计税价格、结算币种及规则币种，按一致口径填报后重算。'],
  sale_price: ['单件售价必须大于 0', '系统需要正售价才能计算贡献利润率。', '核对实际单件售价并填写大于零的金额。'],
  INVALID_RULE_HS_PREFIX_FORMAT: ['规则中的 HS 前缀无效', '系统无法确认该规则的商品范围。', '请维护人员核对规则前缀后重算。'],
  MISSING_THRESHOLD_CURRENCY: ['政策金额门槛缺少币种', '系统无法比较商品价值与规则门槛。', '请维护人员补充规则中的门槛币种。'],
  MISSING_VAT_MEMBER_STATE: ['VAT 规则缺少成员国', '无法确定这项 VAT 规则的目的地。', '请维护人员确认并补齐规则的成员国。'],
  UNSUPPORTED_FEE_TYPE: ['暂不支持此费用类型', '该政策暂时无法用于完整测算。', '请关务人员核对费用类型并单独复核。'],
  MISSING_RULE_EVIDENCE: ['政策证据不完整', '规则缺少可追溯的版本或来源。', '请维护人员核对并补充来源和版本。'],
  MISSING_FIXED_AMOUNT: ['规则缺少固定费金额', '固定费用暂时无法计算。', '请维护人员补齐固定金额和币种。'],
  INVALID_FIXED_AMOUNT: ['规则固定金额超出范围', '固定费用暂时无法计入成本。', '请维护人员核对金额和币种。'],
  MISSING_RATE: ['规则缺少税率', '从价税费暂时无法计算。', '请维护人员核对适用税率。'],
  MISSING_VAT_BASE: ['VAT 计税基础缺失', '系统无法计算进口 VAT。', '请维护人员核对规则的 VAT 税基组成。'],
  INVALID_HYPOTHETICAL_DUTY_RATE: ['假设关税税率无效', '该情景无法计算。', '核对假设税率的范围和精度，或清空该项。'],
  DECIMAL_ARITHMETIC_LIMIT: ['数值超出计算范围', '本次测算无法完成。', '核对金额、税率和小数位后重算。'],
  UNSUPPORTED_FULFILLMENT_MODE: ['履约方式暂不支持', '当前只可估算直邮费用。', '核实商品的实际履约方式，直邮商品可选择 direct。'],
  MATCH_INPUT_MISMATCH: ['商品与匹配记录不一致', '当前规则记录无法用于这次测算。', '重新提交当前商品，获取同一次测算的规则与结果。'],
  DESTINATION_MISMATCH: ['目的地不一致', '匹配规则与测算目的地不同。', '核对市场和欧盟成员国后重新提交。'],
  invalid_margin: ['目标利润率无效', '目标售价无法计算。', '在表单中填写 0 至 100 的百分比。'],
  price_search_budget_exceeded: ['求价尚未完成', '已检查的分币候选未满足目标，但剩余范围超过计算预算；这不代表数学上无解。', '复核成本与目标，必要时另行核算；当前贡献金额仍可查看。'],
  price_out_of_range: ['所需售价超出支持范围', '在支持的 0.01 至 9,999,999,999.99 价格范围内未找到可行售价；不代表更大范围无解。', '复核单位、成本和目标率，避免将超范围价格用于决策。'],
  tax_amount: ['缺少税费金额', '贡献成本未能算全。', '请核对本次税费明细和政策规则后重算。'],
};

export function reviewGuidance(code) {
  const key = ({ currency: 'CURRENCY_MISMATCH', taxable_value: 'MISSING_TAXABLE_VALUE' })[code] ?? code;
  if (!Object.hasOwn(GUIDANCE, key)) return null;
  const [problem, impact, action] = GUIDANCE[key];
  return { problem, impact, action };
}

export function validationReason(field, type, message) {
  const missing = type === 'missing' || message === 'Field required';
  const parts = String(field).split('.');
  if (parts.at(-1) === 'origin') return missing ? 'MISSING_ORIGIN' : 'INVALID_ORIGIN';
  if (missing && parts.includes('taxable_value') && parts.at(-1) === 'currency') return 'MISSING_TAXABLE_CURRENCY';
  if (missing && (parts.includes('taxable_value') || parts.includes('taxable_value_amount'))) {
    return 'MISSING_TAXABLE_VALUE';
  }
  return null;
}
