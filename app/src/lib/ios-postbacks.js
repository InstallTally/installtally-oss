/** @param {{ios_postbacks?: Array<{received_day:string, framework:string, network:string, source_identifier:string, conversion_type:string, window_index:number, postbacks:number, unsigned_values:Array<{value:string,postbacks:number}>}>}} report */
export function postbackRows(report) {
  return (report.ios_postbacks ?? []).filter(row => row.postbacks >= 5).map(row => ({
    ...row,
    window: row.window_index + 1,
    values: row.unsigned_values.filter(item => item.postbacks >= 5)
      .map(item => item.value.replace(':', ' ') + ' × ' + item.postbacks).join(', ') || 'Unavailable'
  }));
}
